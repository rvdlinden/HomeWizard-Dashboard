"""HomeWizard Dashboard: een zijbalk-panel in de stijl van de HomeWizard-app.

De integratie serveert de frontend-bestanden uit deze map en registreert het panel.
De meeste data haalt het panel zelf op via de websocket-sessie van de ingelogde gebruiker
(entity/device registry, states, recorder-statistieken en energie-instellingen). Met het eigen
rekenmodel rekent de integratie de kosten uit met uurprijzen en tarieven (websocket ``hwdash/kosten``).
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from . import rekenmodel
from .const import (
    CONF_ADMIN_ONLY,
    CONF_AREA,
    CONF_ENERGYZERO,
    CONF_GRID_OPERATOR,
    CONF_NORDPOOL,
    CONF_OWN_GRID_COSTS,
    CONF_OWN_TARIFFS,
    CONF_PRICE_MODEL,
    CONF_PRICE_SENSOR,
    CONF_PRICE_SENSOR_KIND,
    CONF_BATTERY_SIGN,
    CONF_FEEDIN,
    CONF_GRID_VIEW,
    CONF_ICON,
    CONF_NETTING,
    CONF_OVERRIDES,
    CONF_PRICE,
    CONF_SOLAR_COUNTER,
    CONF_THEME,
    CONF_TITLE,
    CONF_URL_PATH,
    CONF_YEAR_DAY,
    CONF_YEAR_MONTH,
    DEFAULTS,
    DOMAIN,
    OWN,
    STATIC_URL,
    WEBCOMPONENT,
)
from .kosten import TARIEVEN_PAD, KostenModel, ws_kosten
from .prijzen import PrijsCache

_LOGGER = logging.getLogger(__name__)
FRONTEND_DIR = Path(__file__).parent / "frontend"


def _opt(entry: ConfigEntry, key: str):
    return entry.options.get(key, DEFAULTS[key])


def _file_hash() -> str:
    """Korte hash van de panel-JS, zodat browsers na een update de nieuwe versie laden."""
    data = (FRONTEND_DIR / "hwdash-panel.js").read_bytes()
    return hashlib.sha1(data).hexdigest()[:8]


def nordpool_koppeling(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """De gekozen Nord Pool-koppeling, of anders de eerste die in Home Assistant staat."""
    gekozen = _opt(entry, CONF_NORDPOOL)
    if gekozen:
        return gekozen
    entries = hass.config_entries.async_entries("nordpool")
    return entries[0].entry_id if entries else None


def prijsmodel(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Het prijsmodel dat echt gebruikt wordt: eigen, ha of vast.

    Automatisch is het eigen rekenmodel zodra er een prijsbron is (Nord Pool, EnergyZero of een
    prijs-sensor), en anders de kosten uit het Energie-dashboard zoals vóór versie 2.0.0.
    """
    keuze = _opt(entry, CONF_PRICE_MODEL)
    if keuze != "auto":
        return keuze
    bron = nordpool_koppeling(hass, entry) or _opt(entry, CONF_ENERGYZERO) or _opt(entry, CONF_PRICE_SENSOR)
    return "eigen" if bron else "ha"


async def _async_kostenmodel(hass: HomeAssistant, entry: ConfigEntry) -> KostenModel | None:
    """Zet tarieven en prijscache op voor het eigen rekenmodel."""
    try:
        basis = await hass.async_add_executor_job(rekenmodel.laad_tarieven, TARIEVEN_PAD)
        data = rekenmodel.voeg_samen(basis, _opt(entry, CONF_OWN_TARIFFS) or {})
        beheerder = _opt(entry, CONF_GRID_OPERATOR)
        eigen = rekenmodel.lees_jaarbedragen(_opt(entry, CONF_OWN_GRID_COSTS)) if beheerder == OWN else None
        tarieven = rekenmodel.Tarieven(data, beheerder, eigen)
    except (KeyError, TypeError, ValueError) as err:
        _LOGGER.error("Tarieven voor het eigen rekenmodel zijn ongeldig (%s); "
                      "de kosten komen nu uit het Energie-dashboard", err)
        return None
    prijzen = PrijsCache(hass, nordpool_koppeling(hass, entry), _opt(entry, CONF_AREA),
                         _opt(entry, CONF_ENERGYZERO), _opt(entry, CONF_PRICE_SENSOR),
                         _opt(entry, CONF_PRICE_SENSOR_KIND))
    model = KostenModel(hass, tarieven, prijzen,
                        (int(_opt(entry, CONF_YEAR_DAY)), int(_opt(entry, CONF_YEAR_MONTH))))
    await model.async_start()
    return model


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Registreer statische bestanden en het panel."""
    store = hass.data.setdefault(DOMAIN, {})
    if not store.get("static"):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(FRONTEND_DIR), False)]
        )
        websocket_api.async_register_command(hass, ws_kosten)
        store["static"] = True

    model_keuze = prijsmodel(hass, entry)
    model = await _async_kostenmodel(hass, entry) if model_keuze == "eigen" else None
    if model_keuze == "eigen" and model is None:
        model_keuze = "ha"
    store["model"] = model

    integration = await async_get_integration(hass, DOMAIN)
    file_hash = await hass.async_add_executor_job(_file_hash)

    netting = _opt(entry, CONF_NETTING)
    panel_config = {
        "prijs_kwh": float(_opt(entry, CONF_PRICE)),
        "teruglever_prijs": None if netting else float(_opt(entry, CONF_FEEDIN)),
        "solar_counter": _opt(entry, CONF_SOLAR_COUNTER),
        # "ontladen" (en "-1" uit versies vóór 2.0.0): positief vermogen betekent ontladen
        "battery_power_sign": -1 if _opt(entry, CONF_BATTERY_SIGN) in ("ontladen", "-1") else 1,
        "stroom_totaal": _opt(entry, CONF_GRID_VIEW),
        "jaar_start": [int(_opt(entry, CONF_YEAR_DAY)), int(_opt(entry, CONF_YEAR_MONTH))],
        "thema": _opt(entry, CONF_THEME),
        "overrides": _opt(entry, CONF_OVERRIDES) or {},
        "prijsmodel": model_keuze,
        "saldering_tot": model.tarieven.saldering_tot.isoformat() if model else "2027-01-01",
    }
    url_path = _opt(entry, CONF_URL_PATH)

    if url_path in hass.data.get(frontend.DATA_PANELS, {}):
        frontend.async_remove_panel(hass, url_path)

    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=url_path,
        webcomponent_name=WEBCOMPONENT,
        sidebar_title=_opt(entry, CONF_TITLE),
        sidebar_icon=_opt(entry, CONF_ICON),
        module_url=f"{STATIC_URL}/hwdash-panel.js?v={integration.version}-{file_hash}",
        embed_iframe=False,
        require_admin=bool(_opt(entry, CONF_ADMIN_ONLY)),
        config=panel_config,
    )
    store["url_path"] = url_path
    _LOGGER.debug("HomeWizard-panel geregistreerd op /%s", url_path)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Verwijder het panel uit de zijbalk."""
    model = hass.data.get(DOMAIN, {}).pop("model", None)
    if model:
        model.async_stop()
    url_path = hass.data.get(DOMAIN, {}).pop("url_path", None)
    if url_path and url_path in hass.data.get(frontend.DATA_PANELS, {}):
        frontend.async_remove_panel(hass, url_path)
    return True
