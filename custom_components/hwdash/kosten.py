"""Het eigen rekenmodel in Home Assistant: meterdata uit de recorder, prijzen uit de cache.

Het panel vraagt per periode de kosten op via de websocket (``hwdash/kosten``) en geeft daarbij de
statistieken van de P1-meter (afname en teruglevering) en de opwek mee die het zelf gevonden heeft.
Daarmee rekent :mod:`.rekenmodel` per uur met de uurprijs en de tarieven.

Op de achtergrond vult de prijscache zich met de uurprijzen van het huidige en het vorige
(afreken)jaar, zodat ook de vergelijking met vorig jaar met echte prijzen rekent.
"""
from __future__ import annotations

import asyncio
import calendar
import logging
import time as _time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period, valid_statistic_id
from homeassistant.core import HomeAssistant, callback, valid_entity_id
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from . import rekenmodel
from .const import DOMAIN, MAX_DAGEN_PER_VRAAG, NORDPOOL_MAX_DAGEN_TERUG, UPDATE_MINUTEN
from .prijzen import PrijsCache, _als_datetime, uur_sleutel

_LOGGER = logging.getLogger(__name__)
TARIEVEN_PAD = Path(__file__).parent / "tarieven.json"
MAX_SENSOREN = 10


def jaar_start(vandaag: date, dag: int, maand: int) -> date:
    """Begindatum van het (afreken)jaar waarin ``vandaag`` valt."""
    def op(jaar: int) -> date:
        return date(jaar, maand, min(dag, calendar.monthrange(jaar, maand)[1]))
    kandidaat = op(vandaag.year)
    return kandidaat if kandidaat <= vandaag else op(vandaag.year - 1)


class KostenModel:
    """Tarieven, prijscache en de berekening per periode."""

    def __init__(self, hass: HomeAssistant, tarieven: rekenmodel.Tarieven, prijzen: PrijsCache,
                 jaar_begin: tuple[int, int]) -> None:
        self.hass = hass
        self.tarieven = tarieven
        self.prijzen = prijzen
        self.prijzen.tarieven = tarieven
        self.jaar_begin = jaar_begin
        self.ontbrekende_prijsdagen = 0
        self._versie = 0
        self._uitslagen: dict[tuple, tuple[int, float, dict]] = {}
        self._stop = None
        self._vullen: dict[tuple[date, date], asyncio.Task] = {}
        self._gevuld: dict[tuple[date, date], float] = {}   # wanneer een periode klaar was (monotonic)

    # ------------------------------------------------------------------ achtergrond
    async def async_start(self) -> None:
        await self.prijzen.async_laden()
        self._stop = async_track_time_interval(self.hass, self._async_ronde, timedelta(minutes=UPDATE_MINUTEN))
        self.hass.async_create_background_task(self._async_ronde(), f"{DOMAIN} prijzen ophalen")

    @callback
    def async_stop(self) -> None:
        if self._stop:
            self._stop()
            self._stop = None
        for taak in self._vullen.values():
            taak.cancel()
        self._vullen.clear()

    def bronnen(self) -> dict[str, bool]:
        p = self.prijzen
        return {"nordpool": bool(p.nordpool_entry), "energyzero": bool(p.energyzero_entry), "sensor": bool(p.prijs_sensor)}

    def kan_ophalen(self, begin: date, eind: date) -> bool:
        """Is er een prijsbron die (een deel van) deze dagen kan leveren?"""
        b = self.bronnen()
        recent = (dt_util.now().date() - eind).days <= NORDPOOL_MAX_DAGEN_TERUG
        return b["energyzero"] or b["sensor"] or (b["nordpool"] and recent)

    def start_vullen(self, begin: date, eind: date) -> bool:
        """Haal de ontbrekende uurprijzen van een opgevraagde periode op de achtergrond op.

        Geeft True terug zolang dat bezig is. Dagen die net geprobeerd zijn, slaat de cache over
        (zie PrijsCache), dus zonder bron stopt het vanzelf.
        """
        sleutel = (begin, eind)
        taak = self._vullen.get(sleutel)
        if taak and not taak.done():
            return True
        if not self.kan_ophalen(begin, eind):
            return False
        if _time.monotonic() - self._gevuld.get(sleutel, -1e9) < 6 * 3600:
            return False   # net geprobeerd; wat nu nog ontbreekt, heeft de bron niet

        async def vullen() -> None:
            tz = dt_util.get_default_time_zone()
            try:
                while True:
                    voor = len(self.prijzen.uren)
                    rest = await self.prijzen.async_bijwerken(begin, eind, tz)
                    if len(self.prijzen.uren) != voor:
                        self._versie += 1
                    if not rest:
                        break
                    await asyncio.sleep(1)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Ophalen van uurprijzen voor %s t/m %s mislukt", begin, eind)
            finally:
                self._vullen.pop(sleutel, None)
                self._gevuld[sleutel] = _time.monotonic()
                self._versie += 1   # opnieuw rekenen, ook om "bezig" uit de bewaarde uitkomst te halen

        taak = self.hass.async_create_background_task(vullen(), f"{DOMAIN} prijzen {begin}")
        if taak.done():    # HA start taken direct; antwoordde de bron meteen, dan is het al klaar
            return False
        self._vullen[sleutel] = taak
        return True

    def prijs_bereik(self) -> tuple[date, date]:
        """Van het begin van vorig (afreken)jaar tot en met morgen."""
        vandaag = dt_util.now().date()
        begin = jaar_start(vandaag, *self.jaar_begin)
        vorig = jaar_start(begin - timedelta(days=1), *self.jaar_begin)
        return vorig, vandaag + timedelta(days=1)

    async def _async_ronde(self, _nu: datetime | None = None) -> None:
        tz = dt_util.get_default_time_zone()
        begin, eind = self.prijs_bereik()
        try:
            voor = len(self.prijzen.uren)
            self.ontbrekende_prijsdagen = await self.prijzen.async_bijwerken(begin, eind, tz)
            if len(self.prijzen.uren) != voor:
                self._versie += 1
        except Exception:  # noqa: BLE001 - de volgende ronde probeert het opnieuw
            _LOGGER.exception("Ophalen van uurprijzen mislukt")

    # ------------------------------------------------------------------ meterdata
    async def _async_statistieken(self, ids: set[str], begin: datetime, eind: datetime,
                                  periode: str) -> dict[str, list[dict]]:
        if not ids or eind <= begin:
            return {}
        return await get_instance(self.hass).async_add_executor_job(
            statistics_during_period, self.hass, begin, eind, ids, periode, {"energy": "kWh"}, {"sum"}
        )

    async def async_uren(self, groepen: dict[str, list[str]], begin: datetime, nu: datetime) -> list[rekenmodel.Uur]:
        """kWh per uur uit de statistieken; het lopende uur uit de 5-minutenstatistieken.

        Het verbruik is het verschil in ``sum`` met de vorige rij (de recorder corrigeert ``sum``
        al voor meterwissels en resets). Daarom wordt één uur vóór de periode meegelezen.
        """
        soort_van = {sid: soort for soort, ids in groepen.items() for sid in ids}
        ids = set(soort_van)
        per_uur: dict[str, dict[str, float]] = defaultdict(lambda: {"afname": 0.0, "terug": 0.0, "opwek": 0.0})
        vorige: dict[str, float] = {}

        def verwerk(rijen: dict[str, list[dict]]) -> datetime | None:
            laatste = None
            for sid, lijst in rijen.items():
                soort = soort_van.get(sid)
                if soort is None:
                    continue
                for rij in sorted(lijst, key=lambda r: _als_datetime(r.get("start")) or begin):
                    start = _als_datetime(rij.get("start"))
                    som = rij.get("sum")
                    if start is None or som is None:
                        continue
                    if sid in vorige and start >= begin:
                        per_uur[uur_sleutel(start)][soort] += float(som) - vorige[sid]
                    vorige[sid] = float(som)
                    laatste = max(laatste or start, start)
            return laatste

        laatste = verwerk(await self._async_statistieken(ids, begin - timedelta(hours=1), nu, "hour"))
        rest_begin = max(begin, (laatste or begin - timedelta(hours=1)) + timedelta(hours=1))
        if rest_begin < nu:
            verwerk(await self._async_statistieken(ids, rest_begin, nu, "5minute"))

        uren = []
        for sleutel, w in per_uur.items():
            start = datetime.fromisoformat(sleutel)
            uren.append(rekenmodel.Uur(start, max(w["afname"], 0.0), max(w["terug"], 0.0),
                                       self.prijzen.prijs(start), max(w["opwek"], 0.0)))
        return sorted(uren, key=lambda u: u.start)

    # ------------------------------------------------------------------ berekenen
    async def async_bereken(self, start: date, eind: date, groepen: dict[str, list[str]],
                            nota: bool = False, per_uur: bool = False) -> dict[str, Any]:
        tz = dt_util.get_default_time_zone()
        nu = dt_util.now()
        sleutel = (start, eind, tuple(tuple(sorted(groepen.get(k, []))) for k in ("afname", "terug", "opwek")),
                   nota, per_uur)
        bewaard = self._uitslagen.get(sleutel)
        klaar = datetime.combine(eind, datetime.min.time(), tz) <= nu - timedelta(hours=1)
        if bewaard and bewaard[0] == self._versie and (klaar or _time.monotonic() - bewaard[1] < 60):
            return bewaard[2]

        # ontbrekende prijzen van recente dagen (vandaag, morgen) direct ophalen; oudere vult de achtergrond
        morgen = nu.date() + timedelta(days=1)
        if start <= morgen:
            voor = len(self.prijzen.uren)
            await self.prijzen.async_bijwerken(max(start, nu.date() - timedelta(days=2)),
                                               min(eind - timedelta(days=1), morgen), tz, max_dagen=3)
            if len(self.prijzen.uren) != voor:
                self._versie += 1

        begin = datetime.combine(start, datetime.min.time(), tz).astimezone(timezone.utc)
        einde = min(datetime.combine(eind, datetime.min.time(), tz), nu)
        uren = await self.async_uren(groepen, begin, einde) if einde > begin else []
        for _poging in range(2):
            versie = self._versie
            for i, u in enumerate(uren):     # prijzen kunnen intussen binnengekomen zijn
                if u.markt is None and (p := self.prijzen.prijs(u.start)) is not None:
                    uren[i] = rekenmodel.Uur(u.start, u.afname, u.terug, p, u.opwek)
            uitslag = await self.hass.async_add_executor_job(
                rekenmodel.bereken, uren, self.tarieven, start, eind, nu, tz, nota, per_uur
            )
            bezig = False
            if uitslag["kwaliteit"]["uren_zonder_prijs"]:
                bezig = self.start_vullen(start, min(eind - timedelta(days=1), morgen))
            # was het ophalen meteen klaar (de bron antwoordde direct), dan nog één keer rekenen
            if bezig or self._versie == versie:
                break
        uitslag["leverancier"] = self.tarieven.leverancier_naam
        uitslag["systeembeheerder"] = self.tarieven.systeembeheer_naam
        uitslag["prijzen"] = {**self.prijzen.samenvatting(), "ontbrekende_dagen": self.ontbrekende_prijsdagen,
                              "bezig": bezig, "bronnen": self.bronnen()}
        if len(self._uitslagen) > 50:
            self._uitslagen.clear()
        self._uitslagen[sleutel] = (versie, _time.monotonic(), uitslag)
        return uitslag


def _statistiek_ids(waarde: Any) -> list[str]:
    ids = vol.Schema([str])(waarde or [])
    if len(ids) > MAX_SENSOREN or not all(valid_entity_id(i) or valid_statistic_id(i) for i in ids):
        raise vol.Invalid("ongeldige statistiek")
    return ids


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/kosten",
    vol.Required("start"): str,
    vol.Required("eind"): str,
    vol.Required("afname"): _statistiek_ids,
    vol.Optional("terug", default=[]): _statistiek_ids,
    vol.Optional("opwek", default=[]): _statistiek_ids,
    vol.Optional("nota", default=False): bool,
    vol.Optional("uren", default=False): bool,
})
@websocket_api.async_response
async def ws_kosten(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Kosten van een periode volgens het eigen rekenmodel."""
    model: KostenModel | None = hass.data.get(DOMAIN, {}).get("model")
    if model is None:
        connection.send_error(msg["id"], "niet_actief", "Het eigen rekenmodel staat niet aan")
        return
    try:
        start, eind = date.fromisoformat(msg["start"]), date.fromisoformat(msg["eind"])
    except ValueError:
        connection.send_error(msg["id"], "ongeldige_periode", "Ongeldige datum")
        return
    if not start < eind or (eind - start).days > MAX_DAGEN_PER_VRAAG:
        connection.send_error(msg["id"], "ongeldige_periode", "Ongeldige periode")
        return
    groepen = {"afname": msg["afname"], "terug": msg["terug"], "opwek": msg["opwek"]}
    uitslag = await model.async_bereken(start, eind, groepen, msg["nota"], msg["uren"])
    connection.send_result(msg["id"], uitslag)
