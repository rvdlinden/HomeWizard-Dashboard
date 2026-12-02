"""Integratietests met Home Assistant (pytest-homeassistant-custom-component).

Verbruik en prijzen zijn verzonnen. Nord Pool wordt nagebootst met een eigen actie.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory

from homeassistant.components.recorder import Recorder
from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

DOMAIN = "hwdash"
AFNAME = "sensor.p1_afname"
TERUG = "sensor.p1_terug"
ZON = "sensor.zon_opwek"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def paneel(hass: HomeAssistant):
    """Sla frontend/http over en vang de paneel-instellingen op."""
    for comp in ("frontend", "http", "panel_custom", "websocket_api"):
        hass.config.components.add(comp)
    registreer = AsyncMock()
    with patch("custom_components.hwdash.panel_custom.async_register_panel", registreer), \
         patch("custom_components.hwdash.websocket_api.async_register_command"):
        hass.http = AsyncMock()
        yield registreer


def _importeer(hass: HomeAssistant, sid: str, begin: datetime, per_uur, uren: int) -> None:
    meta = StatisticMetaData(has_mean=False, has_sum=True, name=None, source="recorder",
                             statistic_id=sid, unit_of_measurement="kWh", unit_class="energy",
                             mean_type=0)
    stats, som = [], 1000.0
    for i in range(uren):
        t = begin + timedelta(hours=i)
        som += per_uur(t) if callable(per_uur) else per_uur
        stats.append(StatisticData(start=t, state=som, sum=som))
    async_import_statistics(hass, meta, stats)


def _nordpool(hass: HomeAssistant, gevraagd: list[str]) -> None:
    async def actie(call: ServiceCall):
        dag = datetime.fromisoformat(call.data["date"]).date()
        gevraagd.append(call.data["date"])
        begin = datetime(dag.year, dag.month, dag.day, tzinfo=dt_util.get_default_time_zone()).astimezone(timezone.utc)
        return {"NL": [{"start": (begin + timedelta(hours=h)).isoformat(),
                        "end": (begin + timedelta(hours=h + 1)).isoformat(),
                        "price": 100.0} for h in range(24)]}   # 0,10 EUR/kWh excl. btw
    hass.services.async_register("nordpool", "get_price_indices_for_date", actie,
                                 supports_response=SupportsResponse.ONLY)


async def _ws(hass: HomeAssistant, **velden):
    from custom_components.hwdash.kosten import ws_kosten
    verbinding = MagicMock()
    msg = ws_kosten._ws_schema({"id": 1, "type": "hwdash/kosten", **velden})
    ws_kosten(hass, verbinding, msg)
    await hass.async_block_till_done(wait_background_tasks=True)
    return verbinding


async def test_installatie(hass: HomeAssistant, recorder_mock: Recorder) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    with patch("custom_components.hwdash.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {
            "sidebar_title": "HomeWizard", "sidebar_icon": "mdi:home", "url_path": "homewizard",
            "require_admin": False, "thema": "light"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"]["prijsmodel"] == "auto"


async def test_zonder_prijsbron_blijft_energie_dashboard(hass: HomeAssistant, recorder_mock: Recorder, paneel) -> None:
    entry = MockConfigEntry(domain=DOMAIN, options={})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    config = paneel.call_args.kwargs["config"]
    assert config["prijsmodel"] == "ha"
    assert hass.data[DOMAIN]["model"] is None
    verbinding = await _ws(hass, start="2026-06-01", eind="2026-06-02", afname=[AFNAME])
    verbinding.send_error.assert_called_once()


async def test_eigen_rekenmodel(
    hass: HomeAssistant, recorder_mock: Recorder, freezer: FrozenDateTimeFactory, paneel
) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to("2026-06-03T10:30:00+02:00")
    gevraagd: list[str] = []
    _nordpool(hass, gevraagd)

    begin = datetime(2026, 5, 18, 21, tzinfo=timezone.utc)   # 18-05-2026 23:00 lokaal: één uur vóór 19 mei
    _importeer(hass, AFNAME, begin, 0.5, 24 * 15 + 1)        # t/m 2 juni
    _importeer(hass, TERUG, begin, 0.2, 24 * 15 + 1)
    _importeer(hass, ZON, begin, lambda t: 0.6 if 8 <= t.hour < 16 else 0.0, 24 * 15 + 1)
    await async_wait_recording_done(hass)

    entry = MockConfigEntry(domain=DOMAIN, options={"nordpool_entry": "np1", "jaar_start_dag": 19,
                                                     "jaar_start_maand": 5})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    config = paneel.call_args.kwargs["config"]
    assert config["prijsmodel"] == "eigen" and config["saldering_tot"] == "2027-01-01"
    assert "2026-05-19" in gevraagd and "2026-06-04" in gevraagd   # achtergrond: afrekenjaar t/m morgen

    verbinding = await _ws(hass, start="2026-05-20", eind="2026-05-21", afname=[AFNAME], terug=[TERUG],
                           opwek=[ZON], uren=True)
    verbinding.send_error.assert_not_called()
    res = verbinding.send_result.call_args[0][1]
    dag = res["dagen"][0]
    # 12 kWh afname, 4,8 kWh terug, 0,121 EUR/kWh incl. btw; salderen: inkoop en EB over 7,2 kWh
    assert dag["afname"] == pytest.approx(12) and dag["terug"] == pytest.approx(4.8)
    assert dag["posten"]["levering"] == pytest.approx(12 * 0.121)
    assert dag["posten"]["teruglevering"] == pytest.approx(-4.8 * 0.121)
    assert dag["posten"]["energiebelasting"] == pytest.approx(7.2 * 0.11085, abs=1e-3)
    assert res["kwaliteit"]["uren_zonder_prijs"] == 0
    assert len(res["uren"]) == 24
    # verbruik: afname + opwek - teruglevering = 12 + 8 x 0,6 - 4,8 = 12 kWh (per uur afgetopt op 0)
    tarief = 0.121 + 0.02412 + 0.11085
    assert dag["kosten_verbruik"] == pytest.approx((12 + 8 * (0.6 - 0.2)) * tarief, abs=1e-3)

    # afrekenjaar met nota; prijzen blijven bewaard, oude dagen worden niet opnieuw opgevraagd
    gevraagd.clear()
    verbinding = await _ws(hass, start="2026-05-19", eind="2027-05-19", afname=[AFNAME], terug=[TERUG], nota=True)
    res = verbinding.send_result.call_args[0][1]
    assert "2026-05-19" not in gevraagd
    assert res["nota"]["totaal"] == pytest.approx(res["totaal"] + res["nota"]["correctie"], abs=0.01)
    assert res["leverancier"] == "Eneco dynamisch" and res["systeembeheerder"] == "Stedin t/m 3x25 A"

    # oude periode zonder prijzen: Nord Pool kan niet zo ver terug en EnergyZero is er niet
    verbinding = await _ws(hass, start="2024-03-01", eind="2024-04-01", afname=[AFNAME])
    res = verbinding.send_result.call_args[0][1]
    assert res["prijzen"]["bezig"] is False and res["prijzen"]["bronnen"]["energyzero"] is False

    # ongeldige invoer
    from custom_components.hwdash.kosten import ws_kosten
    with pytest.raises(Exception):
        ws_kosten._ws_schema({"id": 2, "type": "hwdash/kosten", "start": "2026-01-01", "eind": "2026-01-02",
                              "afname": ["geen statistiek"]})
    verbinding = await _ws(hass, start="2020-01-01", eind="2026-01-01", afname=[AFNAME])
    verbinding.send_error.assert_called_once()

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert "model" not in hass.data[DOMAIN]


async def test_opties(hass: HomeAssistant, recorder_mock: Recorder) -> None:
    entry = MockConfigEntry(domain=DOMAIN, options={"sidebar_title": "HomeWizard", "eigen_tarieven": {"x": 1}})
    entry.add_to_hass(hass)
    with patch("custom_components.hwdash.async_setup_entry", return_value=True):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.FORM
        basis = {"sidebar_title": "HomeWizard", "sidebar_icon": "mdi:home", "url_path": "homewizard",
                 "require_admin": False, "thema": "light", "prijs_kwh": 0.4, "saldering": True,
                 "teruglever_prijs": 0.0, "stroom_totaal": "auto", "jaar_start_dag": 19, "jaar_start_maand": 5,
                 "solar_counter": "auto", "battery_power_sign": "ontladen", "prijsmodel": "eigen", "gebied": "NL",
                 "prijs_sensor_soort": "all_in", "netbeheerder": "eigen"}
        result = await hass.config_entries.options.async_configure(result["flow_id"], basis)
        assert result["errors"] == {"eigen_systeembeheer": "geen_jaarbedragen"}
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {**basis, "eigen_systeembeheer": "2026: 400,00\n2027: 410"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["prijsmodel"] == "eigen"
    assert entry.options["eigen_tarieven"] == {}          # leeggemaakt veld blijft niet hangen
    assert entry.options["nordpool_entry"] is None
    assert entry.options["battery_power_sign"] == "ontladen"


@pytest.mark.parametrize(("waarde", "teken"), [("-1", -1), ("1", 1), ("ontladen", -1), ("laden", 1)])
async def test_teken_batterij_ook_oude_waarden(hass: HomeAssistant, recorder_mock: Recorder, paneel,
                                               waarde: str, teken: int) -> None:
    entry = MockConfigEntry(domain=DOMAIN, options={"battery_power_sign": waarde})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert paneel.call_args.kwargs["config"]["battery_power_sign"] == teken


async def test_oude_prijzen_via_energyzero(
    hass: HomeAssistant, recorder_mock: Recorder, freezer: FrozenDateTimeFactory, paneel
) -> None:
    """Open je een oude periode, dan worden de ontbrekende uurprijzen op de achtergrond opgehaald."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to("2026-06-03T10:30:00+02:00")
    gevraagd: list[str] = []

    async def energyzero(call: ServiceCall):
        dag = datetime.fromisoformat(call.data["start"]).date()
        gevraagd.append(dag.isoformat())
        begin = datetime(dag.year, dag.month, dag.day, tzinfo=dt_util.get_default_time_zone()).astimezone(timezone.utc)
        return {"prices": [{"timestamp": (begin + timedelta(hours=h)).isoformat(), "price": 0.2} for h in range(24)]}

    hass.services.async_register("energyzero", "get_energy_prices", energyzero, supports_response=SupportsResponse.ONLY)
    begin = datetime(2024, 3, 4, 23, tzinfo=timezone.utc)    # 5 maart 2024 00:00 lokaal, één uur ervoor
    _importeer(hass, AFNAME, begin, 1.0, 25)
    await async_wait_recording_done(hass)

    entry = MockConfigEntry(domain=DOMAIN, options={"prijsmodel": "eigen", "energyzero_entry": "ez1"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    verbinding = await _ws(hass, start="2024-03-05", eind="2024-03-06", afname=[AFNAME])
    eerste = verbinding.send_result.call_args[0][1]
    assert "2024-03-05" in gevraagd
    if eerste["kwaliteit"]["uren_zonder_prijs"]:      # was het ophalen nog niet klaar, dan nu wel
        assert eerste["prijzen"]["bezig"] is True
    verbinding = await _ws(hass, start="2024-03-05", eind="2024-03-06", afname=[AFNAME])
    res = verbinding.send_result.call_args[0][1]
    assert res["kwaliteit"]["uren_zonder_prijs"] == 0 and res["prijzen"]["bezig"] is False
    assert res["dagen"][0]["posten"]["levering"] == pytest.approx(23 * 0.2 * 1.21)   # eerste uur heeft geen vorige meterstand
    assert await hass.config_entries.async_unload(entry.entry_id)
