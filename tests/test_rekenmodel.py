"""Tests voor het eigen rekenmodel, met verzonnen verbruikscijfers.

Dezelfde rekenregels als het Eneco Dashboard: de vaste posten worden gecontroleerd tegen de manier
waarop ze op een jaarnota staan (dagen x jaarbedrag / dagen in het jaar, per kalenderjaar).
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

MAP = Path(__file__).resolve().parents[1] / "custom_components" / "hwdash"
_spec = importlib.util.spec_from_file_location("hwdash_rekenmodel", MAP / "rekenmodel.py")
rm = importlib.util.module_from_spec(_spec)
sys.modules["hwdash_rekenmodel"] = rm
_spec.loader.exec_module(rm)

TZ = ZoneInfo("Europe/Amsterdam")
DATA = rm.laad_tarieven(MAP / "tarieven.json")


def tarieven():
    return rm.Tarieven(DATA, "stedin_3x25")


def uur(dag: date, h: int, afname: float, terug: float, markt: float | None = 0.10, opwek: float = 0.0):
    start = datetime(dag.year, dag.month, dag.day, h, tzinfo=TZ).astimezone(timezone.utc)
    return rm.Uur(start, afname, terug, markt, opwek)


def jaar(uren, start: date, nu: datetime):
    """Afrekenjaar vanaf ``start``, met nota."""
    return rm.bereken(uren, tarieven(), start, date(start.year + 1, start.month, start.day), nu, TZ, nota=True)


def regels(res, sectie, omschrijving):
    for s in res["nota"]["secties"]:
        if s["naam"].startswith(sectie):
            return [r for r in s["regels"] if r["omschrijving"].startswith(omschrijving)]
    raise AssertionError(sectie)


def test_vaste_posten_volle_periode():
    """Systeembeheer en vermindering per kalenderjaar, zoals op de jaarnota."""
    res = jaar([], date(2025, 5, 19), datetime(2026, 5, 19, tzinfo=TZ))
    sb = regels(res, "Systeembeheer", "Stedin")
    assert [r["aantal"] for r in sb] == [227, 138]
    assert sb[0]["bedrag"] == pytest.approx(294.64, abs=0.005)
    assert sb[1]["bedrag"] == pytest.approx(180.25, abs=0.005)
    verm = regels(res, "Overheidsheffingen", "Vermindering")
    assert verm[0]["aantal"] == pytest.approx(0.622, abs=0.001)   # 227/365
    assert verm[1]["bedrag"] == pytest.approx(-237.80, abs=0.011)  # nota: -237,79
    vast = regels(res, "Leveringskosten", "Vaste leveringskosten")
    assert vast[-1]["aantal"] == pytest.approx(5.581, abs=0.003)   # vanaf 1-12-2025: 5,58 maand x 7,00
    assert vast[-1]["bedrag"] == pytest.approx(39.07, abs=0.02)


def _maanddata():
    """Verzonnen maandtotalen in één uur per maand (afname, teruglevering)."""
    return {
        date(2025, 12, 10): (500, 5),
        date(2026, 1, 10): (600, 7),
        date(2026, 2, 10): (400, 20),
        date(2026, 3, 10): (140, 110),
        date(2026, 4, 10): (70, 210),
        date(2026, 5, 10): (40, 45),
    }


def test_salderen_oudste_eerst():
    uren = [uur(d, 12, a, t) for d, (a, t) in _maanddata().items()]
    res = jaar(uren, date(2025, 12, 1), datetime(2026, 5, 19, tzinfo=TZ))
    # netto per maand: 495, 593, 380, 30, -140, -5 -> overschot 145 gaat van december af
    inkoop = regels(res, "Leveringskosten", "Inkoopvergoeding")
    assert [(r["van"], r["tot"], r["aantal"], r["tarief"]) for r in inkoop] == [
        ("2025-12-01", "2026-02-01", 350 + 593, 0.02258),
        ("2026-02-01", "2026-05-01", 380 + 30 + 0, 0.01849),
        ("2026-05-01", "2026-05-19", 0, 0.02412),
    ]
    eb = regels(res, "Overheidsheffingen", "Energiebelasting")
    assert [(r["aantal"], r["tarief"]) for r in eb] == [(350, 0.12286), (593 + 380 + 30, 0.11085)]
    assert res["nota"]["netto_teruglevering_kwh"] == 0


def test_netto_teruglevering_krijgt_verkoopvergoeding():
    uren = [uur(date(2026, 6, 10), 12, 100, 300), uur(date(2026, 7, 10), 12, 50, 10)]
    res = jaar(uren, date(2026, 5, 19), datetime(2026, 8, 1, tzinfo=TZ))
    assert res["nota"]["netto_teruglevering_kwh"] == 160
    assert regels(res, "Leveringskosten", "Verkoopvergoeding")[0]["aantal"] == 160
    assert sum(r["aantal"] for r in regels(res, "Overheidsheffingen", "Energiebelasting")) == 0


def test_geen_salderen_vanaf_2027():
    uren = [uur(date(2026, 12, 10), 12, 100, 40), uur(date(2027, 1, 10), 12, 100, 40)]
    res = jaar(uren, date(2026, 5, 19), datetime(2027, 2, 1, tzinfo=TZ))
    eb = regels(res, "Overheidsheffingen", "Energiebelasting")
    assert (60, 0.11085) in [(r["aantal"], r["tarief"]) for r in eb]     # 2026: gesaldeerd
    assert (100, 0.1065) in [(r["aantal"], r["tarief"]) for r in eb]     # 2027: alle afname
    verkoop = regels(res, "Leveringskosten", "Verkoopvergoeding")
    assert [(r["aantal"], r["tarief"]) for r in verkoop] == [(40, 0.02159)]
    dag = next(d for d in res["dagen"] if d["datum"] == "2027-01-10")
    assert dag["posten"]["energiebelasting"] == pytest.approx(100 * 0.1065)
    assert dag["posten"]["verkoopvergoeding"] == pytest.approx(40 * 0.02159)


def test_marktprijs_incl_btw_en_negatief():
    uren = [uur(date(2026, 6, 1), 10, 2, 0, markt=-0.05), uur(date(2026, 6, 1), 13, 0, 3, markt=0.10)]
    res = jaar(uren, date(2026, 5, 19), datetime(2026, 6, 2, tzinfo=TZ))
    dag = next(d for d in res["dagen"] if d["datum"] == "2026-06-01")
    assert dag["posten"]["levering"] == pytest.approx(2 * -0.05 * 1.21)
    assert dag["posten"]["teruglevering"] == pytest.approx(-3 * 0.10 * 1.21)


def test_zomertijd_dag_met_25_uur():
    start = datetime(2026, 10, 24, 22, tzinfo=timezone.utc)  # 00:00 lokaal
    uren = [rm.Uur(start + timedelta(hours=i), 1, 0, 0.1) for i in range(25)]
    res = rm.bereken(uren, tarieven(), date(2026, 10, 19), date(2026, 10, 26), datetime(2026, 10, 26, tzinfo=TZ), TZ)
    d = next(x for x in res["dagen"] if x["datum"] == "2026-10-25")
    assert d["uren"] == 25 and d["afname"] == 25


def test_lopende_dag_telt_naar_rato():
    nu = datetime(2026, 6, 1, 12, tzinfo=TZ)
    res = rm.bereken([], tarieven(), date(2026, 6, 1), date(2026, 6, 2), nu, TZ)
    vandaag = res["dagen"][-1]
    assert vandaag["datum"] == "2026-06-01" and vandaag["deel"] == pytest.approx(0.5)
    assert vandaag["posten"]["systeembeheer"] == pytest.approx(476.76 / 365 / 2, abs=1e-4)


def test_toekomst_telt_niet():
    nu = datetime(2026, 6, 1, 12, tzinfo=TZ)
    res = rm.bereken([], tarieven(), date(2026, 6, 1), date(2026, 6, 8), nu, TZ, nota=True)
    assert [d["datum"] for d in res["dagen"]] == ["2026-06-01"]
    res = rm.bereken([], tarieven(), date(2026, 7, 1), date(2026, 7, 8), nu, TZ, nota=True)
    assert res["dagen"] == [] and res["totaal"] == 0 and "nota" not in res


def test_som_dagen_en_nota_sluiten_aan():
    uren = []
    d = date(2026, 5, 19)
    while d < date(2026, 8, 1):
        for h in range(24):
            uren.append(uur(d, h, 0.4, 0.3 if 10 <= h < 16 else 0.0, markt=0.08 + h / 100))
        d += timedelta(days=1)
    res = jaar(uren, date(2026, 5, 19), datetime(2026, 8, 1, tzinfo=TZ))
    # alleen afronding (hele kWh, 5 decimalen) mag het verschil maken
    assert abs(res["nota"]["correctie"]) < 1.0
    assert res["kwaliteit"]["dagen_zonder_data"] == []
    assert res["kwaliteit"]["ontbrekende_tarieven"] == []


def test_dag_kosten_afname_vergoeding_en_verbruik():
    """Kosten van afname min vergoeding voor teruglevering plus vaste posten = dagtotaal."""
    for dag, salderen in ((date(2026, 6, 1), True), (date(2027, 6, 1), False)):
        uren = [uur(dag, 9, 1.5, 0.0, markt=0.20, opwek=0.5), uur(dag, 13, 0.2, 2.0, markt=0.05, opwek=3.0)]
        res = rm.bereken(uren, tarieven(), dag, dag + timedelta(days=1), datetime(dag.year, 7, 1, tzinfo=TZ), TZ,
                         per_uur=True)
        d = res["dagen"][0]
        assert d["kosten_afname"] - d["vergoeding_terug"] + d["vast"] == pytest.approx(d["totaal"], abs=1e-3)
        t = tarieven()
        af9, _ = rm.uurtarieven(0.20, dag, t)
        af13, tr13 = rm.uurtarieven(0.05, dag, t)
        assert tr13 == pytest.approx(af13 if salderen else 0.05 * 1.21 - t.verkoop(dag))
        # verbruik = afname + (opwek - teruglevering), tegen het all-in tarief van dat uur
        assert d["kosten_verbruik"] == pytest.approx(2.0 * af9 + (0.2 + 1.0) * af13, abs=1e-3)
        assert [u[1] for u in res["uren"]] == [pytest.approx(af9, abs=1e-5), pytest.approx(af13, abs=1e-5)]


def test_uren_zonder_prijs():
    dag = date(2026, 6, 1)
    res = rm.bereken([uur(dag, 9, 1.0, 0.0, markt=None)], tarieven(), dag, dag + timedelta(days=1),
                     datetime(2026, 6, 2, tzinfo=TZ), TZ, per_uur=True)
    assert res["kwaliteit"]["uren_zonder_prijs"] == 1
    assert res["uren"][0][1] is None


def test_aanvulling_tarieven_en_jaarbedragen():
    extra = {"leverancier": {"inkoopvergoeding": [{"vanaf": "2027-04-01", "tarief": 0.01}]}}
    t = rm.Tarieven(rm.voeg_samen(DATA, extra), "stedin_3x25")
    assert t.inkoop(date(2027, 3, 31)) == 0.00611
    assert t.inkoop(date(2027, 4, 1)) == 0.01
    eigen = rm.Tarieven(DATA, "stedin_3x25", eigen_systeembeheer={2026: 365.0})
    assert eigen.systeembeheer_jaar(2026) == 365.0
    assert rm.lees_jaarbedragen("2026: 400,00\n2027=410") == {2026: 400.0, 2027: 410.0}
    with pytest.raises(KeyError):
        rm.Tarieven(DATA, "onbekend")


def test_ontbrekende_tarieven_als_periode():
    """Ontbrekende tarieven per post als één periode, niet per dag."""
    res = rm.bereken([uur(date(2024, 3, 5), 9, 1.0, 0.0)], tarieven(), date(2024, 3, 1), date(2024, 4, 1),
                     datetime(2024, 4, 1, tzinfo=TZ), TZ)
    ontbrekend = res["kwaliteit"]["ontbrekende_tarieven"]
    assert "inkoopvergoeding 2024-03-01 t/m 2024-03-31" in ontbrekend
    assert "vaste leveringskosten 2024-03-01 t/m 2024-03-31" in ontbrekend
    assert "systeembeheerkosten 2024" in ontbrekend
    assert not any("energiebelasting" in x for x in ontbrekend)   # 2024 staat in de tabel
    dag = next(d for d in res["dagen"] if d["datum"] == "2024-03-05")
    assert dag["posten"]["energiebelasting"] == pytest.approx(0.13165, abs=1e-4)


def test_eigen_tarieven_vullen_oude_jaren_aan():
    extra = {"leverancier": {"inkoopvergoeding": [{"vanaf": "2024-01-01", "tarief": 0.02}],
                             "vaste_leveringskosten_per_maand": [{"vanaf": "2024-01-01", "tarief": 6.0}]},
             "systeembeheer": {"stedin_3x25": {"per_jaar": {"2024": 400.0}}}}
    t = rm.Tarieven(rm.voeg_samen(DATA, extra), "stedin_3x25")
    assert t.inkoop(date(2024, 3, 1)) == 0.02 and t.inkoop(date(2026, 3, 1)) == 0.01849
    assert t.systeembeheer_jaar(2024) == 400.0 and t.systeembeheer_jaar(2026) == 476.76
    res = rm.bereken([], t, date(2024, 3, 1), date(2024, 4, 1), datetime(2024, 4, 1, tzinfo=TZ), TZ)
    assert res["kwaliteit"]["ontbrekende_tarieven"] == []
