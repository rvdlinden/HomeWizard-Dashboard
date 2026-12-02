"""Eigen rekenmodel van HomeWizard Dashboard: stroomkosten van een dynamisch contract.

Rekent per uur met de marktprijs en een tarieventabel met ingangsdata, en bouwt voor een periode
de nota na zoals een energieleverancier hem op de jaarnota zet. Puur Python, zonder Home
Assistant-imports, zodat het los te testen is.

Rekenregels:

* Verbruik en teruglevering worden per uur tegen de marktprijs (incl. btw) verrekend, bruto.
* Tot de einddatum van de salderingsregeling (1-1-2027) worden inkoopvergoeding en energiebelasting
  alleen geheven over gesaldeerde kWh. Per dag en per uur betekent dat: teruglevering krijgt
  hetzelfde tarief als afname. Op de nota wordt per periode (maand of tariefperiode) afname min
  teruglevering genomen; een overschot gaat naar de oudste perioden die nog netto verbruik hebben.
  Wat daarna overblijft is netto teruglevering, waarover verkoopvergoeding wordt betaald.
* Na de salderingsregeling: inkoopvergoeding en energiebelasting over alle afname,
  verkoopvergoeding over alle teruglevering.
* Vaste leveringskosten per maand, systeembeheerkosten per dag en de vermindering
  energiebelasting per jaar worden naar rato van de periode berekend, per kalenderjaar.

Uitkomst van :func:`bereken`:

* ``dagen``: kosten per dag volgens het uurtarief, met de posten apart, plus de kosten van de afname,
  de vergoeding voor de teruglevering en de kosten van het hele stroomverbruik (net + eigen opwek).
* ``uren`` (optioneel): per uur het all-in tarief voor afname en teruglevering.
* ``nota`` (optioneel): de periode opgebouwd als een jaarnota (hele kWh, tarieven op 5 decimalen).
  Het verschil met de som van de dagen staat als ``correctie``.
"""
from __future__ import annotations

import calendar
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

POSTEN = (
    "levering",          # afname x marktprijs incl. btw
    "teruglevering",     # - teruglevering x marktprijs incl. btw
    "inkoopvergoeding",
    "verkoopvergoeding",
    "energiebelasting",
    "vaste_levering",
    "systeembeheer",
    "vermindering",
)
VAST = ("vaste_levering", "systeembeheer", "vermindering")


# --------------------------------------------------------------------------- tarieven


def _datum(waarde: str | date) -> date:
    return waarde if isinstance(waarde, date) else date.fromisoformat(str(waarde))


def laad_tarieven(pad: str | Path) -> dict[str, Any]:
    """Lees het tarievenbestand (JSON)."""
    return json.loads(Path(pad).read_text(encoding="utf-8"))


def voeg_samen(basis: dict[str, Any], aanvulling: dict[str, Any] | None) -> dict[str, Any]:
    """Voeg eigen tarieven toe aan het tarievenbestand.

    Lijsten met ``vanaf`` worden samengevoegd (een regel met dezelfde ingangsdatum vervangt de
    bestaande), woordenboeken worden recursief bijgewerkt en losse waarden vervangen.
    """
    if not aanvulling:
        return basis
    resultaat = dict(basis)
    for sleutel, waarde in aanvulling.items():
        oud = resultaat.get(sleutel)
        if isinstance(oud, dict) and isinstance(waarde, dict):
            resultaat[sleutel] = voeg_samen(oud, waarde)
        elif isinstance(oud, list) and isinstance(waarde, list):
            per_datum = {str(r.get("vanaf")): r for r in oud if isinstance(r, dict)}
            for regel in waarde:
                if isinstance(regel, dict) and "vanaf" in regel:
                    per_datum[str(regel["vanaf"])] = regel
            resultaat[sleutel] = sorted(per_datum.values(), key=lambda r: str(r["vanaf"]))
        else:
            resultaat[sleutel] = waarde
    return resultaat


def lees_jaarbedragen(tekst: str | None) -> dict[int, float]:
    """'2026: 476,76' per regel (of gescheiden door komma/puntkomma) -> {2026: 476.76}."""
    uit: dict[int, float] = {}
    for jaar, bedrag in re.findall(r"(\d{4})\s*[:=]\s*(-?\d+(?:[.,]\d+)?)", tekst or ""):
        uit[int(jaar)] = float(bedrag.replace(",", "."))
    return uit


class Tarieven:
    """Opzoeken van tarieven op een datum."""

    def __init__(
        self,
        data: dict[str, Any],
        systeembeheerder: str,
        eigen_systeembeheer: dict[int, float] | None = None,
    ) -> None:
        self.data = data
        self.saldering_tot = _datum(data["saldering_tot"])
        lev = data["leverancier"]
        self.leverancier_naam = lev.get("naam", "")
        self._inkoop = self._reeks(lev.get("inkoopvergoeding", []))
        self._verkoop = self._reeks(lev.get("verkoopvergoeding", []))
        self._vast = self._reeks(lev.get("vaste_leveringskosten_per_maand", []))
        self._btw = sorted((_datum(r["vanaf"]), float(r["procent"])) for r in data["btw"])
        self._eb = {int(j): v for j, v in data["energiebelasting"].items()}
        if eigen_systeembeheer is not None:
            self._sb = {int(j): float(v) for j, v in eigen_systeembeheer.items()}
            self.systeembeheer_naam = "Systeembeheerkosten (eigen tarief)"
        else:
            sb = data["systeembeheer"].get(systeembeheerder)
            if sb is None:
                raise KeyError(f"Onbekende netbeheerder: {systeembeheerder}")
            self._sb = {int(j): float(v) for j, v in sb["per_jaar"].items()}
            self.systeembeheer_naam = sb.get("naam", systeembeheerder)
        self.ontbrekend: set[str] = set()
        self._ontbrekend_op: dict[str, set[date]] = {}

    def wis_ontbrekend(self) -> None:
        self.ontbrekend = set()
        self._ontbrekend_op = {}

    def ontbrekend_lijst(self) -> list[str]:
        """Ontbrekende tarieven, met aaneengesloten dagen samengevoegd tot één periode."""
        uit = set(self.ontbrekend)
        for naam, dagen in self._ontbrekend_op.items():
            reeks = sorted(dagen)
            begin = vorige = reeks[0]
            for d in reeks[1:] + [None]:
                if d is not None and d == vorige + timedelta(days=1):
                    vorige = d
                    continue
                uit.add(f"{naam} {begin.isoformat()}" if begin == vorige
                        else f"{naam} {begin.isoformat()} t/m {vorige.isoformat()}")
                if d is not None:
                    begin = vorige = d
        return sorted(uit)

    @staticmethod
    def _reeks(regels: list[dict[str, Any]]) -> list[tuple[date, float]]:
        return sorted((_datum(r["vanaf"]), float(r["tarief"])) for r in regels)

    def _op(self, reeks: list[tuple[date, float]], dag: date, naam: str) -> float:
        waarde = None
        for vanaf, tarief in reeks:
            if vanaf <= dag:
                waarde = tarief
            else:
                break
        if waarde is None:
            self._ontbrekend_op.setdefault(naam, set()).add(dag)
            return 0.0
        return waarde

    def btw_factor(self, dag: date) -> float:
        procent = 21.0
        for vanaf, pct in self._btw:
            if vanaf <= dag:
                procent = pct
        return 1 + procent / 100

    def inkoop(self, dag: date) -> float:
        return self._op(self._inkoop, dag, "inkoopvergoeding")

    def verkoop(self, dag: date) -> float:
        return self._op(self._verkoop, dag, "verkoopvergoeding")

    def vaste_levering(self, dag: date) -> float:
        return self._op(self._vast, dag, "vaste leveringskosten")

    def energiebelasting(self, dag: date) -> float:
        regel = self._eb.get(dag.year)
        if regel is None:
            self.ontbrekend.add(f"energiebelasting {dag.year}")
            return 0.0
        return float(regel["tarief"])

    def vermindering(self, jaar: int) -> float:
        regel = self._eb.get(jaar)
        if regel is None:
            self.ontbrekend.add(f"vermindering energiebelasting {jaar}")
            return 0.0
        return float(regel["vermindering"])

    def systeembeheer_jaar(self, jaar: int) -> float:
        if jaar not in self._sb:
            self.ontbrekend.add(f"systeembeheerkosten {jaar}")
            return 0.0
        return self._sb[jaar]

    def wisseldata(self) -> set[date]:
        """Alle data waarop een tarief verandert (voor de indeling in perioden)."""
        data = {d for d, _ in self._inkoop + self._verkoop + self._vast}
        data.add(self.saldering_tot)
        return data


# --------------------------------------------------------------------------- hulpfuncties


@dataclass(frozen=True)
class Uur:
    """Eén uur: start (tijdzone-bewust), kWh afname, teruglevering en opwek, marktprijs excl. btw (EUR/kWh)."""

    start: datetime
    afname: float
    terug: float
    markt: float | None
    opwek: float = 0.0


def dagen_in_jaar(jaar: int) -> int:
    return 366 if calendar.isleap(jaar) else 365


def _middernacht(dag: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(dag, time(), tz)


def _eerste_van_maanden(begin: date, eind: date) -> set[date]:
    data = set()
    d = date(begin.year, begin.month, 1)
    while d < eind:
        if d > begin:
            data.add(d)
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return data


def maanden_tussen(begin: datetime, eind: datetime, tz: ZoneInfo) -> float:
    """Aantal maanden tussen twee momenten: hele maanden plus het deel van de begin- en eindmaand."""
    totaal = 0.0
    d = date(begin.date().year, begin.date().month, 1)
    while True:
        m_begin = _middernacht(d, tz)
        volgende = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        m_eind = _middernacht(volgende, tz)
        if m_begin >= eind:
            break
        overlap = (min(eind, m_eind) - max(begin, m_begin)).total_seconds()
        if overlap > 0:
            totaal += overlap / (m_eind - m_begin).total_seconds()
        d = volgende
    return totaal


def dagen_tussen(begin: datetime, eind: datetime, tz: ZoneInfo) -> float:
    """Aantal (kalender)dagen tussen twee momenten, met het deel van een lopende dag."""
    if eind <= begin:
        return 0.0
    hele = (eind.date() - begin.date()).days
    dag_eind = _middernacht(eind.date(), tz)
    volgende = _middernacht(eind.date() + timedelta(days=1), tz)
    deel = (eind - dag_eind).total_seconds() / (volgende - dag_eind).total_seconds()
    dag_begin = _middernacht(begin.date(), tz)
    volgende_b = _middernacht(begin.date() + timedelta(days=1), tz)
    deel_b = (begin - dag_begin).total_seconds() / (volgende_b - dag_begin).total_seconds()
    return hele + deel - deel_b


def _r2(x: float) -> float:
    return round(x + 0.0, 2)


# --------------------------------------------------------------------------- rekenen


@dataclass
class _Dag:
    datum: date
    afname: float = 0.0
    terug: float = 0.0
    opwek: float = 0.0
    waarde_afname: float = 0.0   # som afname x marktprijs incl. btw
    waarde_terug: float = 0.0
    kosten_afname: float = 0.0   # afname x all-in uurtarief (markt incl. btw + inkoop + energiebelasting)
    vergoeding_terug: float = 0.0
    kosten_verbruik: float = 0.0  # (afname + eigen opwek) x all-in uurtarief
    uren: int = 0
    uren_zonder_prijs: int = 0


@dataclass
class _Periode:
    begin: date
    eind: date            # exclusief
    afname: float = 0.0
    terug: float = 0.0
    waarde_afname: float = 0.0
    waarde_terug: float = 0.0
    salderen: bool = True
    gesaldeerd: int = 0   # gesaldeerde kWh na verdelen van overschotten
    extra: dict = field(default_factory=dict)


def _regel(omschrijving: str, begin: date, eind: date, aantal: float, eenheid: str,
           tarief: float, bedrag: float) -> dict[str, Any]:
    return {
        "omschrijving": omschrijving,
        "van": begin.isoformat(),
        "tot": eind.isoformat(),
        "aantal": aantal,
        "eenheid": eenheid,
        "tarief": tarief,
        "bedrag": _r2(bedrag),
    }


def _samenvoegen(perioden: list[tuple[date, date, int, float]], omschrijving: str) -> list[dict[str, Any]]:
    """Voeg aaneengesloten perioden met hetzelfde tarief samen tot één notaregel (kWh x tarief)."""
    regels: list[dict[str, Any]] = []
    huidig: list | None = None
    for begin, eind, kwh, tarief in perioden:
        if huidig and huidig[3] == tarief and huidig[1] == begin:
            huidig[1] = eind
            huidig[2] += kwh
        else:
            if huidig:
                regels.append(huidig)
            huidig = [begin, eind, kwh, tarief]
    if huidig:
        regels.append(huidig)
    return [_regel(omschrijving, b, e, k, "kWh", t, k * t) for b, e, k, t in regels]


def uurtarieven(markt: float, dag: date, tarieven: Tarieven) -> tuple[float, float]:
    """All-in tarief per kWh voor afname en de vergoeding per kWh teruglevering in dit uur.

    Tijdens het salderen krijgt teruglevering hetzelfde tarief als afname (inclusief inkoopvergoeding
    en energiebelasting); daarna de marktprijs min de verkoopvergoeding.
    """
    prijs = markt * tarieven.btw_factor(dag)
    afname = prijs + tarieven.inkoop(dag) + tarieven.energiebelasting(dag)
    terug = afname if dag < tarieven.saldering_tot else prijs - tarieven.verkoop(dag)
    return afname, terug


def bereken(
    uren: list[Uur],
    tarieven: Tarieven,
    start: date,
    eind: date,
    nu: datetime,
    tz: ZoneInfo,
    nota: bool = False,
    per_uur: bool = False,
) -> dict[str, Any]:
    """Bereken de kosten van ``start`` tot ``eind`` (exclusief, lokale data), tot hooguit ``nu``.

    Met ``nota`` ook de opbouw als jaarnota, met ``per_uur`` ook het all-in tarief per uur.
    """
    tarieven.wis_ontbrekend()
    begin_dt = _middernacht(start, tz)
    eind_dt = min(_middernacht(eind, tz), max(nu, begin_dt))
    laatste_dag = (eind_dt - timedelta(microseconds=1)).date() if eind_dt > begin_dt else start - timedelta(days=1)

    # ---- uren per lokale dag
    dagen: dict[date, _Dag] = {}
    d = start
    while d <= laatste_dag:
        dagen[d] = _Dag(d)
        d += timedelta(days=1)
    uur_uit: list[list] = []
    for uur in sorted(uren, key=lambda u: u.start):
        lokaal = uur.start.astimezone(tz)
        if lokaal < begin_dt or lokaal >= eind_dt:
            continue
        dag = dagen.get(lokaal.date())
        if dag is None:
            continue
        dag.uren += 1
        dag.afname += uur.afname
        dag.terug += uur.terug
        dag.opwek += uur.opwek
        if uur.markt is None:
            if uur.afname or uur.terug or uur.opwek:
                dag.uren_zonder_prijs += 1
            if per_uur:
                uur_uit.append([int(uur.start.timestamp() * 1000), None, None])
            continue
        prijs = uur.markt * tarieven.btw_factor(dag.datum)
        dag.waarde_afname += uur.afname * prijs
        dag.waarde_terug += uur.terug * prijs
        t_af, t_terug = uurtarieven(uur.markt, dag.datum, tarieven)
        dag.kosten_afname += uur.afname * t_af
        dag.vergoeding_terug += uur.terug * t_terug
        zelf = max(uur.opwek - uur.terug, 0.0)
        dag.kosten_verbruik += (uur.afname + zelf) * t_af
        if per_uur:
            uur_uit.append([int(uur.start.timestamp() * 1000), round(t_af, 5), round(t_terug, 5)])

    # ---- kosten per dag (uurtarief)
    dag_uit: list[dict[str, Any]] = []
    for dag in dagen.values():
        dt0 = _middernacht(dag.datum, tz)
        dt1 = _middernacht(dag.datum + timedelta(days=1), tz)
        deel = 1.0 if eind_dt >= dt1 else max(0.0, (eind_dt - dt0) / (dt1 - dt0))
        diy = dagen_in_jaar(dag.datum.year)
        salderen = dag.datum < tarieven.saldering_tot
        netto = dag.afname - dag.terug
        inkoop_t = tarieven.inkoop(dag.datum)
        eb_t = tarieven.energiebelasting(dag.datum)
        posten = {
            "levering": dag.waarde_afname,
            "teruglevering": -dag.waarde_terug,
            "inkoopvergoeding": (netto if salderen else dag.afname) * inkoop_t,
            "verkoopvergoeding": 0.0 if salderen else dag.terug * tarieven.verkoop(dag.datum),
            "energiebelasting": (netto if salderen else dag.afname) * eb_t,
            "vaste_levering": tarieven.vaste_levering(dag.datum) * 12 / diy * deel,
            "systeembeheer": tarieven.systeembeheer_jaar(dag.datum.year) / diy * deel,
            "vermindering": -tarieven.vermindering(dag.datum.year) / diy * deel,
        }
        vast = sum(posten[k] for k in VAST)
        dag_uit.append({
            "datum": dag.datum.isoformat(),
            "afname": round(dag.afname, 3),
            "terug": round(dag.terug, 3),
            "posten": {k: round(v, 4) for k, v in posten.items()},
            "totaal": round(sum(posten.values()), 4),
            "vast": round(vast, 4),
            "kosten_afname": round(dag.kosten_afname, 4),
            "vergoeding_terug": round(dag.vergoeding_terug, 4),
            "kosten_verbruik": round(dag.kosten_verbruik, 4),
            "uren": dag.uren,
            "uren_zonder_prijs": dag.uren_zonder_prijs,
            "deel": round(deel, 4),
        })

    totaal_posten = {k: round(sum(d["posten"][k] for d in dag_uit), 4) for k in POSTEN}
    dag_totaal = sum(d["totaal"] for d in dag_uit)
    uit: dict[str, Any] = {
        "periode": {"begin": start.isoformat(), "eind": eind.isoformat(), "tot": eind_dt.isoformat()},
        "saldering_tot": tarieven.saldering_tot.isoformat(),
        "dagen": dag_uit,
        "posten": totaal_posten,
        "totaal": _r2(dag_totaal),
        "verbruik": {"afname_kwh": round(sum(d.afname for d in dagen.values()), 3),
                     "terug_kwh": round(sum(d.terug for d in dagen.values()), 3)},
        "kwaliteit": {
            "uren_zonder_prijs": sum(d.uren_zonder_prijs for d in dagen.values()),
            "dagen_zonder_data": [d.datum.isoformat() for d in dagen.values()
                                  if d.uren == 0 and _middernacht(d.datum + timedelta(days=1), tz) <= nu],
        },
    }
    if per_uur:
        uit["uren"] = uur_uit
    if nota and dagen:
        uit["nota"] = _nota(dagen, tarieven, start, laatste_dag, eind_dt, tz, dag_totaal)
    uit["kwaliteit"]["ontbrekende_tarieven"] = tarieven.ontbrekend_lijst()
    return uit


def _nota(dagen: dict[date, _Dag], tarieven: Tarieven, start: date, laatste_dag: date,
          eind_dt: datetime, tz: ZoneInfo, dag_totaal: float) -> dict[str, Any]:
    """De periode als jaarnota: perioden per maand, gesplitst op tariefwijzigingen en het einde van salderen."""
    eind_nota = laatste_dag + timedelta(days=1)
    grenzen = {start, eind_nota}
    grenzen |= _eerste_van_maanden(start, eind_nota)
    grenzen |= {g for g in tarieven.wisseldata() if start < g < eind_nota}
    grenzen |= {date(j, 1, 1) for j in range(start.year + 1, eind_nota.year + 1) if start < date(j, 1, 1) < eind_nota}
    grenzen_lijst = sorted(grenzen)
    perioden = [
        _Periode(b, e, salderen=e <= tarieven.saldering_tot)
        for b, e in zip(grenzen_lijst, grenzen_lijst[1:])
    ]
    for dag in dagen.values():
        for p in perioden:
            if p.begin <= dag.datum < p.eind:
                p.afname += dag.afname
                p.terug += dag.terug
                p.waarde_afname += dag.waarde_afname
                p.waarde_terug += dag.waarde_terug
                break

    # salderen: oudste eerst
    sal = [p for p in perioden if p.salderen]
    netto = [round(p.afname) - round(p.terug) for p in sal]
    overschot = sum(-n for n in netto if n < 0)
    for p, n in zip(sal, netto):
        p.gesaldeerd = max(n, 0)
    for p in sal:
        neem = min(p.gesaldeerd, overschot)
        p.gesaldeerd -= neem
        overschot -= neem
    netto_teruglevering = overschot

    levering: list[dict[str, Any]] = []
    for p in perioden:
        kwh = round(p.afname)
        tarief = round(p.waarde_afname / p.afname, 5) if p.afname > 0 else 0.0
        levering.append(_regel("Verbruik stroom", p.begin, p.eind, kwh, "kWh", tarief, kwh * tarief))
    for p in perioden:
        kwh = round(p.terug)
        tarief = -round(p.waarde_terug / p.terug, 5) if p.terug > 0 else 0.0
        levering.append(_regel("Teruglevering (marktprijs)", p.begin, p.eind, kwh, "kWh", tarief, kwh * tarief))

    inkoop_in = [
        (p.begin, p.eind, p.gesaldeerd if p.salderen else round(p.afname), tarieven.inkoop(p.begin))
        for p in perioden
    ]
    levering += _samenvoegen(inkoop_in, "Inkoopvergoeding verbruik stroom")

    verkoop_in = [
        (p.begin, p.eind, round(p.terug), tarieven.verkoop(p.begin)) for p in perioden if not p.salderen
    ]
    if sal and netto_teruglevering > 0:
        laatste = sal[-1]
        verkoop_in.insert(0, (sal[0].begin, laatste.eind, netto_teruglevering, tarieven.verkoop(laatste.begin)))
    levering += _samenvoegen(verkoop_in, "Verkoopvergoeding stroom")

    # vaste leveringskosten per tariefperiode
    vast_grenzen = sorted({start, eind_nota} | {g for g, _ in tarieven._vast if start < g < eind_nota})
    for b, e in zip(vast_grenzen, vast_grenzen[1:]):
        t0 = _middernacht(b, tz)
        t1 = min(_middernacht(e, tz), eind_dt)
        maanden = maanden_tussen(t0, t1, tz)
        tarief = tarieven.vaste_levering(b)
        levering.append(_regel("Vaste leveringskosten stroom", b, e, round(maanden, 3), "maand", tarief, maanden * tarief))

    # systeembeheer en vermindering per kalenderjaar
    systeembeheer: list[dict[str, Any]] = []
    vermindering: list[dict[str, Any]] = []
    jaar_grenzen = sorted({start, eind_nota} | {date(j, 1, 1) for j in range(start.year + 1, eind_nota.year + 1)
                                                if start < date(j, 1, 1) < eind_nota})
    for b, e in zip(jaar_grenzen, jaar_grenzen[1:]):
        t0 = _middernacht(b, tz)
        t1 = min(_middernacht(e, tz), eind_dt)
        dagen_n = dagen_tussen(t0, t1, tz)
        diy = dagen_in_jaar(b.year)
        jaarbedrag = tarieven.systeembeheer_jaar(b.year)
        systeembeheer.append(_regel(tarieven.systeembeheer_naam, b, e, round(dagen_n, 2), "dagen",
                                    round(jaarbedrag / diy, 5), dagen_n * jaarbedrag / diy))
        verm = tarieven.vermindering(b.year)
        vermindering.append(_regel("Vermindering energiebelasting", b, e, round(dagen_n / diy, 3), "jaar",
                                   -verm, -verm * dagen_n / diy))

    eb_in = [
        (p.begin, p.eind, p.gesaldeerd if p.salderen else round(p.afname), tarieven.energiebelasting(p.begin))
        for p in perioden
    ]
    heffingen = _samenvoegen(eb_in, "Energiebelasting op levering van stroom") + vermindering

    secties = [
        {"naam": "Leveringskosten stroom incl. teruglevering", "regels": levering},
        {"naam": "Systeembeheerkosten stroom", "regels": systeembeheer},
        {"naam": "Overheidsheffingen stroom", "regels": heffingen},
    ]
    for s in secties:
        s["totaal"] = _r2(sum(r["bedrag"] for r in s["regels"]))
    nota_totaal = _r2(sum(s["totaal"] for s in secties))
    return {
        "secties": secties,
        "totaal": nota_totaal,
        "som_dagen": _r2(dag_totaal),
        "correctie": _r2(nota_totaal - dag_totaal),
        "netto_teruglevering_kwh": netto_teruglevering,
    }
