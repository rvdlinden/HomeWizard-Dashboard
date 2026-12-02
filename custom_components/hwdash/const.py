"""Constanten voor de HomeWizard Dashboard-integratie."""

DOMAIN = "hwdash"
STATIC_URL = "/hwdash_static"
WEBCOMPONENT = "hwdash-panel"

CONF_TITLE = "sidebar_title"
CONF_ICON = "sidebar_icon"
CONF_URL_PATH = "url_path"
CONF_ADMIN_ONLY = "require_admin"
CONF_PRICE = "prijs_kwh"
CONF_NETTING = "saldering"
CONF_FEEDIN = "teruglever_prijs"
CONF_SOLAR_COUNTER = "solar_counter"
CONF_BATTERY_SIGN = "battery_power_sign"
CONF_GRID_VIEW = "stroom_totaal"
CONF_YEAR_DAY = "jaar_start_dag"
CONF_YEAR_MONTH = "jaar_start_maand"
CONF_THEME = "thema"
CONF_OVERRIDES = "overrides"
# eigen rekenmodel (2.0.0)
CONF_PRICE_MODEL = "prijsmodel"
CONF_NORDPOOL = "nordpool_entry"
CONF_AREA = "gebied"
CONF_ENERGYZERO = "energyzero_entry"
CONF_PRICE_SENSOR = "prijs_sensor"
CONF_PRICE_SENSOR_KIND = "prijs_sensor_soort"
CONF_GRID_OPERATOR = "netbeheerder"
CONF_OWN_GRID_COSTS = "eigen_systeembeheer"
CONF_OWN_TARIFFS = "eigen_tarieven"

PRICE_MODELS = ["auto", "eigen", "ha", "vast"]
PRICE_SENSOR_KINDS = ["markt_excl_btw", "markt_incl_btw", "all_in"]
OWN = "eigen"

DEFAULTS = {
    CONF_TITLE: "HomeWizard",
    CONF_ICON: "mdi:home-lightning-bolt",
    CONF_URL_PATH: "homewizard",
    CONF_ADMIN_ONLY: False,
    CONF_PRICE: 0.40,
    CONF_NETTING: True,
    CONF_FEEDIN: 0.0,
    CONF_SOLAR_COUNTER: "auto",
    CONF_BATTERY_SIGN: "laden",
    CONF_GRID_VIEW: "auto",
    CONF_YEAR_DAY: 1,
    CONF_YEAR_MONTH: 1,
    CONF_THEME: "light",
    CONF_OVERRIDES: {},
    CONF_PRICE_MODEL: "auto",
    CONF_NORDPOOL: None,
    CONF_AREA: "NL",
    CONF_ENERGYZERO: None,
    CONF_PRICE_SENSOR: None,
    CONF_PRICE_SENSOR_KIND: "markt_excl_btw",
    CONF_GRID_OPERATOR: "stedin_3x25",
    CONF_OWN_GRID_COSTS: "",
    CONF_OWN_TARIFFS: {},
}

UPDATE_MINUTEN = 15             # prijscache bijvullen
NORDPOOL_MAX_DAGEN_TERUG = 60   # de Nord Pool-actie geeft prijzen van maximaal ~2 maanden terug
MAX_PRIJSDAGEN_PER_RONDE = 31   # zo vult de cache zich geleidelijk, zonder de API te belasten
MAX_DAGEN_PER_VRAAG = 400       # langste periode die het panel in één keer mag opvragen
