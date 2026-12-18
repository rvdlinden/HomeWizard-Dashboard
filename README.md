# HomeWizard Dashboard voor Home Assistant

Een zijbalk-panel voor Home Assistant dat eruitziet en werkt als de HomeWizard Energy-app.
De data komt uit de HomeWizard-integratie die je al in HA hebt draaien.

- **Indeling als de app:** een kop met opwek, zelfvoorzienend, net, kosten en teruglevering,
  daaronder kaarten met grafieken voor stroomverbruik, stroom totaal, zelfvoorzienend,
  zonnepanelen, batterij (laden, ontladen en laadniveau), elke warmtepomp, de watermeter en
  Overvoltage (spanning per fase met de grens van 253 V).
- **Levend huis in de kop:** dag- of nachthemel (volgt `sun.sun`) en live stroomlijnen vanuit
  de P1-meter: afname van het net (paars), teruglevering (groen), zonnepanelen (groen),
  batterij laden en ontladen (beide groen), de warmtepomp (paars, pas boven 20 W zodat
  stand-by niet meetelt) en stromend water (blauw) zodra de watermeter doorstroming meet. De batterijstapel toont het aantal gevonden batterijen (max. 4).
- **Week, Maand en Jaar** als gegroepeerde staafgrafieken zoals de app (afname, teruglevering,
  zelfvoorzienend, laden en ontladen naast elkaar); Maand toont staven per weeknummer.
- **Vorig jaar vergelijken:** met de klok-knop links in de datumnavigatie verschijnt in Week,
  Maand en Jaar per staafkleur een dunne, lichtere lijn met dezelfde periode een jaar eerder
  (week 48 tegenover week 48). Elk punt staat midden op de staaf met dezelfde kleur; de lijn ligt
  achter de staven, de punten ervoor. Niet bij Overvoltage. De keuze wordt per apparaat onthouden.
- **Detailscherm per grafiek:** tik op het icoon van een kaart. Schermvullend met legenda, de
  geselecteerde staaf met alle waarden en de waarde boven elke staaf; kantel je telefoon voor een
  liggende weergave. De terug-pijl (of de terugknop) brengt je terug.
- **Licht en donker thema:** het donkere thema heeft geen tegels, laat de grafieken in elkaar
  overlopen en laat lijnen, staven en waarden gloeien in hun eigen kleur. Wisselen kan met de
  zon/maan-knop rechtsboven of via de optie *Thema*.
- **Zwevende periodekiezer:** Nu, Dag, Week, Maand en Jaar met datumnavigatie; geldt voor alle
  kaarten tegelijk. Aanraakcursor met waarden per grafiek. Hetzelfde kleurgebruik als de app
  (paars = afname/laden, groen = opwek/teruglevering/ontladen, blauw = zelfvoorzienend/water).
- **Zelfvoorzienend** telt zoals de app: opwek min teruglevering (dus ook wat de batterij in
  gaat). Stroomverbruik is afname van het net plus zelfvoorzienend. Bij Dag en Nu toont de
  grafiek drie vlakken over elkaar: verbruik (paars) achter, opwek (groen) in het midden en
  zelfvoorzienend (blauw) vooraan.
- **Stroom totaal** toont bij saldering de netto afname (afname min teruglevering) met de netto
  kosten, net als de app. Zonder saldering (standaard vanaf 2027) staan afname met kosten en
  teruglevering met vergoeding apart.
- **Eigen rekenmodel voor de kosten (vanaf 2.0.0):** het dashboard rekent zelf per uur met de
  marktprijs van Nord Pool en een tarieventabel, los van de prijzen in het Energie-dashboard. Alle
  posten van een dynamisch contract tellen mee: marktprijs incl. btw, inkoopvergoeding,
  verkoopvergoeding (vanaf 2027), energiebelasting, vaste leveringskosten, systeembeheerkosten en de
  vermindering energiebelasting. Tot 1 januari 2027 gelden de salderingsregels: inkoopvergoeding en
  energiebelasting alleen over gesaldeerde kWh. Zie *Eigen rekenmodel* hieronder.
- **Kosten** in de kop en bij Stroom totaal zijn alle kosten van de periode, inclusief de vaste
  kosten naar rato. Bij Jaar is het het bedrag van de jaarnota (saldering over het hele jaar).
  Tik op **Kosten ›** in de kop, of op het bedrag in het detailscherm van Stroom totaal, voor de
  opbouw zoals op een nota.
- **Kosten van het stroomverbruik** (net + zelfvoorzienend) worden per uur berekend met de all-in
  uurprijs (marktprijs incl. btw + inkoopvergoeding + energiebelasting).
- Zonder eigen rekenmodel komen de kosten, net als vóór 2.0.0, uit de kostenstatistieken van het
  Energie-dashboard, of uit een vaste prijs.
- **Automatische detectie** van de P1-meter, watermeter, plug-in batterijen en kWh-meters.
  Zon en warmtepomp worden herkend aan de apparaatnaam. Van de P1-meter worden ook de
  spanning per fase en het batterijgroep-vermogen (`battery_group_power`) gebruikt, als die
  entiteiten ingeschakeld zijn. Het batterijgroep-vermogen heeft voorrang op de som van de
  losse batterijen.
- Werkt in de browser en in de HA Companion-app, en gebruikt je ingelogde sessie.
  Je hebt dus geen tokens of losse servers nodig.

## Vereisten

- Home Assistant **2024.6** of nieuwer.
- [HACS](https://hacs.xyz/docs/use/) is geïnstalleerd (alleen nodig voor installatie via HACS).
- De officiële **HomeWizard**-integratie is in Home Assistant ingesteld, met je HomeWizard-apparaten
  (P1-meter, kWh-meters, watermeter, plug-in batterijen). Het dashboard gebruikt de gegevens van
  die integratie en heeft zelf geen verbinding met de apparaten.
- Voor het eigen rekenmodel: de **Nord Pool**-integratie van Home Assistant (uurprijzen). Optioneel
  **EnergyZero** voor prijzen ouder dan twee maanden, bijvoorbeeld voor *Vorig jaar vergelijken*.
- Zonder Nord Pool: optioneel het **Energie-dashboard** van Home Assistant met prijzen of kosten;
  anders wordt een vaste prijs gebruikt.

## Installatie via HACS (aanbevolen)

Dit dashboard staat niet in de standaardlijst van HACS. Je voegt het daarom eenmalig toe
als *custom repository*.

[![Openen in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=rvdlinden&repository=HomeWizard-Dashboard&category=integration)

Met de knop hierboven kun je stap 1 t/m 3 overslaan. Liever met de hand:

1. Open in Home Assistant **HACS** in de zijbalk.
2. Kies rechtsboven **⋮ → Custom repositories**.
3. Vul in:
   - **Repository:** `https://github.com/rvdlinden/HomeWizard-Dashboard`
   - **Type:** `Integration`

   en kies **Add**. Sluit daarna het venster.
4. Zoek in HACS op **HomeWizard Dashboard**, open het en kies rechtsonder **Download**.
   Bevestig met **Download**.
5. Herstart Home Assistant: **Instellingen → Systeem → ⏻ (rechtsboven) → Home Assistant herstarten**.
6. Ga naar **Instellingen → Apparaten & diensten → + Integratie toevoegen**, zoek op
   **HomeWizard Dashboard** en volg de stappen. Je kunt hier de naam, het icoon en het URL-pad
   van het panel kiezen, of de standaardwaarden laten staan.
7. In de zijbalk staat nu **HomeWizard**. Ververs de pagina (of herstart de Companion-app) als
   je het nog niet ziet.

De HomeWizard-apparaten worden automatisch gevonden. Onder het tandwiel rechtsboven in het
dashboard zie je wat er gedetecteerd is. Prijzen en overige instellingen pas je aan via
**Instellingen → Apparaten & diensten → HomeWizard Dashboard → Configureren** (zie *Opties*).

### Bijwerken

HACS meldt een nieuwe versie vanzelf onder **Instellingen → Updates** en in HACS zelf. Kies
**Update**, herstart Home Assistant en ververs de pagina in je browser of de Companion-app.

### Verwijderen

1. **Instellingen → Apparaten & diensten → HomeWizard Dashboard → ⋮ → Verwijderen.**
2. In HACS: open **HomeWizard Dashboard → ⋮ → Verwijderen**.
3. Herstart Home Assistant.

## Handmatige installatie (zonder HACS)

1. Download de nieuwste release van
   [github.com/rvdlinden/HomeWizard-Dashboard/releases](https://github.com/rvdlinden/HomeWizard-Dashboard/releases)
   (*Source code (zip)*) en pak hem uit.
2. Kopieer de map `custom_components/hwdash` naar `/config/custom_components/hwdash` op je Home
   Assistant (bijv. met de Samba- of File editor-add-on).
3. Herstart Home Assistant en voeg de integratie toe zoals in stap 6 hierboven.

Bij een handmatige installatie werk je bij door de map `hwdash` te vervangen door die uit een
nieuwe release en Home Assistant te herstarten.

## Opties

Via **HomeWizard Dashboard → Configureren** stel je het volgende in:

| Optie | Uitleg |
|---|---|
| Naam, icoon, URL-pad | Hoe en waar het panel in de zijbalk staat (standaard `/homewizard`) |
| Alleen beheerders | Verbergt het panel voor gewone gebruikers |
| Thema | `Licht`, `Donker` of `Volg Home Assistant`. De zon/maan-knop rechtsboven in het panel overschrijft dit per apparaat |
| Prijsmodel | `Automatisch` (eigen rekenmodel zodra er een prijsbron is, anders het Energie-dashboard), `Eigen rekenmodel`, `Energie-dashboard van Home Assistant` of `Vaste prijs` |
| Nord Pool-koppeling, gebied | Bron van de uurprijzen. Leeg laten: de eerste Nord Pool-koppeling wordt gebruikt. Gebied standaard `NL` |
| EnergyZero-koppeling | Optioneel: prijzen ouder dan twee maanden (Nord Pool levert maximaal twee maanden terug) |
| Eigen prijs-sensor, soort | Optioneel: een sensor met statistieken van de uurprijs (markt excl. btw, markt incl. btw of all-in) als laatste bron |
| Netbeheerder | Systeembeheerkosten: `Stedin t/m 3x25 A` of `Eigen bedragen per jaar` (bijv. `2026: 476,76`, één regel per jaar) |
| Eigen tarieven | Aanvulling op `tarieven.json`, in dezelfde opbouw (zie hieronder) |
| Vaste stroomprijs | Bij het prijsmodel `Vaste prijs`, en als het Energie-dashboard geen kostenstatistiek heeft |
| Saldering / terugleverprijs | Hoe teruglevering verrekend wordt bij een vaste prijs |
| Weergave Stroom totaal | `Automatisch` (netto t/m 2026, afname en teruglevering apart vanaf 1 jan 2027), `Altijd netto` of `Apart` |
| Startdag en -maand jaaroverzicht | Laat het jaar beginnen op je afrekendatum (titel 2026/2027). Het jaaroverzicht toont gewone kalendermaanden; alleen de afrekenmaand is gedeeld. Bijv. start 15 april: 15–30 april, mei t/m maart, 1–14 april |
| Opwekteller | Welke teller van de zon-kWh-meter de opwek is: `auto`, `import` of `export` |
| Teken batterijvermogen | Zet dit om als laden en ontladen in het panel verwisseld zijn |
| Overrides | Koppel sensoren handmatig als de detectie iets mist |

Een voorbeeld voor overrides:

```yaml
solar:
  - name: Zonnepanelen
    energy: sensor.zonnepanelen_energie_export
    power: sensor.zonnepanelen_vermogen
grid:
  voltage: [sensor.p1_spanning_fase_1, sensor.p1_spanning_fase_2, sensor.p1_spanning_fase_3]
  battery_power: sensor.p1_battery_group_power
wp:
  - {name: Binnenunit, kind: binnen, energy: sensor.wp_binnen_energie_import, power: sensor.wp_binnen_vermogen}
  - {name: Buitenunit, kind: buiten, energy: sensor.wp_buiten_energie_import, power: sensor.wp_buiten_vermogen}
```

Onder het tandwiel in het panel zie je welke sensoren er gedetecteerd zijn.

## Eigen rekenmodel

Het rekenmodel staat in de integratie zelf en heeft geen andere dashboards of de prijzen in het
Energie-dashboard nodig. Per uur wordt afname en teruglevering van de P1-meter (uit de
recorder-statistieken) vermenigvuldigd met de marktprijs van dat uur en de tarieven die op die dag
gelden:

| Post | Berekening |
|---|---|
| Verbruik en teruglevering | kWh × marktprijs incl. btw, per uur |
| Inkoopvergoeding, energiebelasting | t/m 2026 over afname min teruglevering (saldering), vanaf 2027 over alle afname |
| Verkoopvergoeding | vanaf 2027 over alle teruglevering; t/m 2026 alleen over netto teruglevering op jaarbasis |
| Vaste leveringskosten | per maand, naar rato per dag |
| Systeembeheerkosten | per jaar, naar rato per dag (per kalenderjaar) |
| Vermindering energiebelasting | per jaar, naar rato per dag (per kalenderjaar) |

Dag, Week en Maand tellen de dagen op. Jaar loopt van je afrekendatum (*Startdag en -maand
jaaroverzicht*) en wordt opgebouwd als de jaarnota: per maand afname min teruglevering op hele kWh,
een overschot gaat naar de oudste maanden, en wat overblijft krijgt verkoopvergoeding. Het verschil met
de som van de dagen staat in de kostenopbouw. Vorig jaar vergelijken rekent met dezelfde regels.

Uurprijzen worden bewaard in `.storage/hwdash.prijzen`. Op de achtergrond vult de cache zich elk
kwartier met het huidige en het vorige (afreken)jaar, maximaal 31 dagen per ronde. Open je een
oudere periode, dan worden de ontbrekende prijzen van die periode direct op de achtergrond opgehaald
en werkt het scherm zichzelf bij. Nord Pool levert maximaal twee maanden terug; voor oudere prijzen is
de EnergyZero-integratie nodig (optie *EnergyZero-koppeling*). Uren zonder prijs tellen zonder
variabele kosten mee; de kostenopbouw meldt hoeveel dat er zijn.

De tarieven staan in `custom_components/hwdash/tarieven.json`: die van een dynamisch contract van
Eneco (vanaf november 2025), de energiebelasting en vermindering (vanaf 2023) en de
systeembeheerkosten van Stedin (vanaf 2025). Wijken jouw tarieven af, is er een nieuw tarief, of wil
je oudere periodes doorrekenen, vul dan de optie *Eigen tarieven* in. Alle bedragen zijn inclusief
btw. Regels met dezelfde ingangsdatum vervangen de standaardregel; jaarbedragen vul je per jaar aan,
bijvoorbeeld:

```json
{"leverancier": {"inkoopvergoeding": [{"vanaf": "2024-01-01", "tarief": 0.02},
                                      {"vanaf": "2027-04-01", "tarief": 0.01}],
                 "vaste_leveringskosten_per_maand": [{"vanaf": "2024-01-01", "tarief": 6.5}]},
 "systeembeheer": {"stedin_3x25": {"per_jaar": {"2024": 400.00}}}}
```

De bedragen in dit voorbeeld zijn verzonnen; neem die van je eigen jaarnota of leverancier over.

> Zet de prijzen in het Energie-dashboard pas uit nadat versie 2.0.0 is geïnstalleerd en het
> eigen rekenmodel actief is (de kostenopbouw opent als je op *Kosten ›* tikt).

## Hoe het werkt

De integratie serveert de frontend vanaf `/hwdash_static/` en registreert een custom panel.
Met het eigen rekenmodel rekent de integratie de kosten uit; het panel haalt ze op met het
websocket-commando `hwdash/kosten`.
De URL van het panel bevat een hash van het JS-bestand, zodat browsers na een update vanzelf
de nieuwe versie laden. Het panel haalt zijn data via de websocket-API op uit de entity- en
device-registry, `recorder/statistics_during_period` en `energy/get_prefs`. De
Dag-weergave gebruikt de 5-minutenstatistiek. Is die al opgeschoond, standaard na 10 dagen,
dan valt de weergave terug op uurwaarden.

## Ontwikkeling

```
custom_components/hwdash/
  __init__.py, config_flow.py, const.py   registratie van het panel en de opties
  rekenmodel.py, tarieven.json            het eigen rekenmodel (puur Python) en de tarieven
  kosten.py, prijzen.py                   meterdata, prijscache en het websocket-commando
  frontend/hwdash-panel.js                het panel: datalaag (HwData) en weergave
  frontend/chart.umd.min.js               Chart.js
```

Tests: `pip install -r requirements_test.txt` en daarna `pytest`.

Het panel is één JavaScript-module zonder build-stap: pas `hwdash-panel.js` aan en herlaad
de integratie. Verhoog bij een release `version` in `manifest.json` en `HWDASH_VERSION` in
`hwdash-panel.js`, en maak een GitHub-release met tag `X.Y.Z`, zodat HACS de update meldt.
