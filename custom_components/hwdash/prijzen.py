"""Marktprijzen per uur, met een blijvende cache.

Bronnen, in volgorde:
1. Nord Pool (kernintegratie): de actie geeft prijzen van maximaal ongeveer twee maanden terug.
2. EnergyZero (kernintegratie, optioneel): ook oudere dagen.
3. Een eigen prijs-sensor met recorder-statistieken (optioneel), bijvoorbeeld een bestaande
   template-sensor met de all-in prijs van je leverancier.

Elke opgehaalde dag wordt bewaard in ``.storage``, zodat prijzen niet opnieuw opgehaald hoeven te
worden en ook beschikbaar blijven als de bron ze niet meer levert.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, MAX_PRIJSDAGEN_PER_RONDE, NORDPOOL_MAX_DAGEN_TERUG
from .rekenmodel import Tarieven

_LOGGER = logging.getLogger(__name__)
OPSLAG_VERSIE = 1


def _als_datetime(waarde: Any) -> datetime | None:
    if isinstance(waarde, datetime):
        dt = waarde
    elif isinstance(waarde, (int, float)):
        dt = datetime.fromtimestamp(waarde, tz=timezone.utc)
    else:
        dt = dt_util.parse_datetime(str(waarde))
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def uur_sleutel(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0).isoformat()


def _per_uur(punten: list[tuple[datetime, float]]) -> dict[str, float]:
    """Middel kwartier- of uurprijzen per uur."""
    groepen: dict[str, list[float]] = defaultdict(list)
    for dt, prijs in punten:
        groepen[uur_sleutel(dt)].append(prijs)
    return {k: sum(v) / len(v) for k, v in groepen.items()}


class PrijsCache:
    """Uurprijzen (EUR/kWh, excl. btw) per UTC-uur."""

    def __init__(
        self,
        hass: HomeAssistant,
        nordpool_entry: str | None,
        gebied: str,
        energyzero_entry: str | None,
        prijs_sensor: str | None,
        prijs_sensor_soort: str,
    ) -> None:
        self.hass = hass
        self._store: Store = Store(hass, OPSLAG_VERSIE, f"{DOMAIN}.prijzen")
        self.nordpool_entry = nordpool_entry
        self.gebied = gebied or "NL"
        self.energyzero_entry = energyzero_entry
        self.prijs_sensor = prijs_sensor
        self.prijs_sensor_soort = prijs_sensor_soort
        self.uren: dict[str, float] = {}
        self.bron_per_dag: dict[str, str] = {}
        self._geprobeerd: dict[str, datetime] = {}
        self.tarieven: Tarieven | None = None

    async def async_laden(self) -> None:
        data = await self._store.async_load() or {}
        self.uren = {k: float(v) for k, v in data.get("uren", {}).items()}
        self.bron_per_dag = dict(data.get("bron_per_dag", {}))

    async def _async_opslaan(self) -> None:
        await self._store.async_save({"uren": self.uren, "bron_per_dag": self.bron_per_dag})

    def prijs(self, start: datetime) -> float | None:
        return self.uren.get(uur_sleutel(start))

    @staticmethod
    def _uren_van_dag(dag: date, tz: ZoneInfo) -> list[str]:
        begin = datetime.combine(dag, time(), tz)
        eind = datetime.combine(dag + timedelta(days=1), time(), tz)
        sleutels = []
        t = begin.astimezone(timezone.utc)
        while t < eind:
            sleutels.append(uur_sleutel(t))
            t += timedelta(hours=1)
        return sleutels

    def ontbrekende_uren(self, dag: date, tz: ZoneInfo) -> int:
        return sum(1 for k in self._uren_van_dag(dag, tz) if k not in self.uren)

    async def async_bijwerken(self, begin: date, eind: date, tz: ZoneInfo,
                              max_dagen: int = MAX_PRIJSDAGEN_PER_RONDE) -> int:
        """Haal ontbrekende dagen op tussen ``begin`` en ``eind`` (inclusief), nieuwste eerst.

        Geeft het aantal dagen terug dat nog ontbreekt en later opnieuw geprobeerd kan worden.
        """
        nu = dt_util.utcnow()
        vandaag = dt_util.now().date()
        dagen = []
        d = eind
        while d >= begin:   # nieuwste eerst: de Nord Pool-periode is beperkt
            if self.ontbrekende_uren(d, tz):
                laatst = self._geprobeerd.get(d.isoformat())
                if d >= vandaag - timedelta(days=1) or laatst is None or nu - laatst > timedelta(hours=6):
                    dagen.append(d)
            d -= timedelta(days=1)
        gewijzigd = False
        for dag in dagen[:max_dagen]:
            self._geprobeerd[dag.isoformat()] = nu
            prijzen, bron = await self._async_haal_dag(dag, tz, vandaag)
            nieuw = {k: v for k, v in prijzen.items() if k in set(self._uren_van_dag(dag, tz))}
            if nieuw:
                self.uren.update(nieuw)
                self.bron_per_dag[dag.isoformat()] = bron
                gewijzigd = True
        if gewijzigd:
            await self._async_opslaan()
        return max(0, len(dagen) - max_dagen)

    async def _async_haal_dag(self, dag: date, tz: ZoneInfo, vandaag: date) -> tuple[dict[str, float], str]:
        if self.nordpool_entry and (vandaag - dag).days <= NORDPOOL_MAX_DAGEN_TERUG:
            prijzen = await self._async_nordpool(dag)
            if prijzen:
                return prijzen, "nordpool"
        if self.energyzero_entry:
            prijzen = await self._async_energyzero(dag)
            if prijzen:
                return prijzen, "energyzero"
        if self.prijs_sensor:
            prijzen = await self._async_sensor(dag, tz)
            if prijzen:
                return prijzen, "sensor"
        return {}, ""

    async def _async_actie(self, domein: str, actie: str, data: dict[str, Any]) -> dict[str, Any] | None:
        if not self.hass.services.has_service(domein, actie):
            return None
        try:
            return await self.hass.services.async_call(
                domein, actie, data, blocking=True, return_response=True
            )
        except Exception as err:  # noqa: BLE001 - elke fout betekent: probeer een andere bron
            _LOGGER.debug("%s.%s voor %s mislukt: %s", domein, actie, data.get("date") or data.get("start"), err)
            return None

    async def _async_nordpool(self, dag: date) -> dict[str, float]:
        basis = {"config_entry": self.nordpool_entry, "date": dag.isoformat(),
                 "areas": [self.gebied], "currency": "EUR"}
        antwoord = await self._async_actie("nordpool", "get_price_indices_for_date", {**basis, "resolution": 60})
        if not antwoord:
            antwoord = await self._async_actie("nordpool", "get_prices_for_date", basis)
        if not antwoord:
            return {}
        punten = []
        for regel in antwoord.get(self.gebied, []) or []:
            start = _als_datetime(regel.get("start"))
            if start is not None and regel.get("price") is not None:
                punten.append((start, float(regel["price"]) / 1000))   # EUR/MWh -> EUR/kWh
        return _per_uur(punten)

    async def _async_energyzero(self, dag: date) -> dict[str, float]:
        antwoord = await self._async_actie("energyzero", "get_energy_prices", {
            "config_entry": self.energyzero_entry,
            "incl_vat": False,
            "start": f"{dag.isoformat()} 00:00:00",
            "end": f"{dag.isoformat()} 23:59:59",
        })
        if not antwoord:
            return {}
        punten = []
        for regel in antwoord.get("prices", []) or []:
            start = _als_datetime(regel.get("timestamp"))
            if start is not None and regel.get("price") is not None:
                punten.append((start, float(regel["price"])))
        return _per_uur(punten)

    async def _async_sensor(self, dag: date, tz: ZoneInfo) -> dict[str, float]:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import statistics_during_period

        begin = datetime.combine(dag, time(), tz)
        eind = datetime.combine(dag + timedelta(days=1), time(), tz)
        try:
            rijen = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period, self.hass, begin, eind, {self.prijs_sensor},
                "hour", None, {"mean"},
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Statistieken van %s voor %s mislukt: %s", self.prijs_sensor, dag, err)
            return {}
        uit: dict[str, float] = {}
        for rij in rijen.get(self.prijs_sensor, []):
            start = _als_datetime(rij.get("start"))
            waarde = rij.get("mean")
            if start is None or waarde is None:
                continue
            uit[uur_sleutel(start)] = self._naar_markt(float(waarde), start.astimezone(tz).date())
        return uit

    def _naar_markt(self, waarde: float, dag: date) -> float:
        """Reken een sensorprijs terug naar marktprijs excl. btw."""
        if self.prijs_sensor_soort == "markt_excl_btw" or self.tarieven is None:
            return waarde
        btw = self.tarieven.btw_factor(dag)
        if self.prijs_sensor_soort == "markt_incl_btw":
            return waarde / btw
        # all_in = markt x btw + inkoopvergoeding + energiebelasting
        return (waarde - self.tarieven.inkoop(dag) - self.tarieven.energiebelasting(dag)) / btw

    def samenvatting(self) -> dict[str, Any]:
        bronnen: dict[str, int] = defaultdict(int)
        for bron in self.bron_per_dag.values():
            bronnen[bron] += 1
        return {"uren_in_cache": len(self.uren), "dagen_per_bron": dict(bronnen)}
