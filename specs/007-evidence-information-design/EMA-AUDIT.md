# EU approval dates: IDC 2016 audit

31 IDC records; 33 exact EMA trade-name matches. The source year is literal, not a bug in the date formatter. This comparison uses EMA’s **marketing authorisation date** (not the decision date for the latest procedure), compared at year precision. Same year is not proof of an exact day. Do not extrapolate to products outside these 31.

- IDC source: `data/idc/therapeutics.csv`; dataset pin `f5a381206c37585b1fd2f120d9b188c86360534a`; CSV SHA-256 `6641dc2fa89fa4cebe6453658351d7a3e222f26e292a826a19e4b87741ded5d7`.
- EMA source: [official medicines JSON report](https://www.ema.europa.eu/en/documents/report/medicines-output-medicines_json-report_en.json), report timestamp `2026-12-28T06:01:31Z`. Match human medicine by exact trade-name spelling, case-insensitive, then check active substance; split the two comma-separated trade-name records.
- ARANESP: exact product match; retain IDC “Darbepoetin alpha” and report EMA “darbepoetin alfa” as a spelling variant. For SILAPO, BIOPOIN and EPORATIO the EMA substance is different, not merely a spelling variant. Do not infer identity or assign the difference badge to these rows. For the two multi-brand IDC rows the authorisations are product-specific; neither is selected as the row’s single date.
- Recommendation: show the literal IDC year in the UI for all records. For the verified single-product mismatches only, optionally add the separate text link **EMA date differs**. No IDC edits, no automatic reporting, no live lookup.

- 21 IDC records: confirmed difference.
- 5 IDC records: same year.
- 2 IDC records: multiple authorisations.
- 3 IDC records: identity conflict.

| IDC ID | IDC trade name(s) | IDC year | EMA product and date | Finding |
|---|---|---:|---|---|
| `PR_0003` | HUMIRA | 2016 | [Humira — 2003-09-08](https://www.ema.europa.eu/en/medicines/human/EPAR/humira) | confirmed difference |
| `PR_0010` | ADCETRIS | 2016 | [Adcetris — 2012-10-25](https://www.ema.europa.eu/en/medicines/human/EPAR/adcetris) | confirmed difference |
| `PR_0084` | ILARIS | 2016 | [Ilaris — 2009-10-23](https://www.ema.europa.eu/en/medicines/human/EPAR/ilaris) | confirmed difference |
| `PR_0092` | ERBITUX | 2016 | [Erbitux — 2004-06-29](https://www.ema.europa.eu/en/medicines/human/EPAR/erbitux) | confirmed difference |
| `PR_0108` | DARZALEX | 2016 | [Darzalex — 2016-05-20](https://www.ema.europa.eu/en/medicines/human/EPAR/darzalex) | same year |
| `PR_0110` | ARANESP | 2016 | [Aranesp — 2001-06-08](https://www.ema.europa.eu/en/medicines/human/EPAR/aranesp) | confirmed difference |
| `PR_0112` | PROLIA, XGEVA | 2016 | [Prolia — 2010-05-26](https://www.ema.europa.eu/en/medicines/human/EPAR/prolia) | multiple authorisations |
| `PR_0112` | PROLIA, XGEVA | 2016 | [Xgeva — 2011-07-13](https://www.ema.europa.eu/en/medicines/human/EPAR/xgeva) | multiple authorisations |
| `PR_0126` | SOLIRIS, BEKEMV | 2016 | [Soliris — 2007-06-20](https://www.ema.europa.eu/en/medicines/human/EPAR/soliris) | multiple authorisations |
| `PR_0126` | SOLIRIS, BEKEMV | 2016 | [Bekemv — 2023-04-19](https://www.ema.europa.eu/en/medicines/human/EPAR/bekemv) | multiple authorisations |
| `PR_0131` | EMPLICITI | 2016 | [Empliciti — 2016-05-11](https://www.ema.europa.eu/en/medicines/human/EPAR/empliciti) | same year |
| `PR_0142` | ENBREL | 2016 | [Enbrel — 2000-02-02](https://www.ema.europa.eu/en/medicines/human/EPAR/enbrel) | confirmed difference |
| `PR_0167` | SIMPONI | 2016 | [Simponi — 2009-10-01](https://www.ema.europa.eu/en/medicines/human/EPAR/simponi) | confirmed difference |
| `PR_0177` | REMICADE | 2016 | [Remicade — 1999-08-13](https://www.ema.europa.eu/en/medicines/human/EPAR/remicade) | confirmed difference |
| `PR_0180` | INFLECTRA | 2016 | [Inflectra — 2013-09-10](https://www.ema.europa.eu/en/medicines/human/EPAR/inflectra) | confirmed difference |
| `PR_0173` | ZEVALIN | 2016 | [Zevalin — 2004-01-16](https://www.ema.europa.eu/en/medicines/human/EPAR/zevalin) | confirmed difference |
| `PR_0174` | PRAXBIND | 2016 | [Praxbind — 2015-11-20](https://www.ema.europa.eu/en/medicines/human/EPAR/praxbind) | confirmed difference |
| `PR_0229` | MIRCERA | 2016 | [Mircera — 2007-07-20](https://www.ema.europa.eu/en/medicines/human/EPAR/mircera) | confirmed difference |
| `PR_0251` | SYNAGIS | 2016 | [Synagis — 1999-08-13](https://www.ema.europa.eu/en/medicines/human/EPAR/synagis) | confirmed difference |
| `PR_0256` | ONCASPAR | 2016 | [Oncaspar — 2016-01-14](https://www.ema.europa.eu/en/medicines/human/EPAR/oncaspar) | same year |
| `PR_0348` | HERCEPTIN | 2016 | [Herceptin — 2000-08-28](https://www.ema.europa.eu/en/medicines/human/EPAR/herceptin) | confirmed difference |
| `PR_0294` | LUCENTIS | 2016 | [Lucentis — 2007-01-22](https://www.ema.europa.eu/en/medicines/human/EPAR/lucentis) | confirmed difference |
| `PR_0361` | STELARA | 2016 | [Stelara — 2009-01-16](https://www.ema.europa.eu/en/medicines/human/EPAR/stelara) | confirmed difference |
| `PR_0363` | ENTYVIO | 2016 | [Entyvio — 2014-05-22](https://www.ema.europa.eu/en/medicines/human/EPAR/entyvio) | confirmed difference |
| `PR_0417` | FLIXABI | 2016 | [Flixabi — 2016-05-26](https://www.ema.europa.eu/en/medicines/human/EPAR/flixabi) | same year |
| `PR_0409` | BINOCRIT | 2016 | [Binocrit — 2007-08-28](https://www.ema.europa.eu/en/medicines/human/EPAR/binocrit) | confirmed difference |
| `PR_0410` | EPOETIN ALFA HEXAL | 2016 | [Epoetin Alfa Hexal — 2007-08-27](https://www.ema.europa.eu/en/medicines/human/EPAR/epoetin-alfa-hexal) | confirmed difference |
| `PR_0413` | SILAPO | 2016 | [Silapo — 2007-12-18](https://www.ema.europa.eu/en/medicines/human/EPAR/silapo) | identity conflict |
| `PR_0414` | BIOPOIN | 2016 | [Biopoin — 2009-10-23](https://www.ema.europa.eu/en/medicines/human/EPAR/biopoin) | identity conflict |
| `PR_0415` | EPORATIO | 2016 | [Eporatio — 2009-10-29](https://www.ema.europa.eu/en/medicines/human/EPAR/eporatio) | identity conflict |
| `PR_0253` | VECTIBIX | 2016 | [Vectibix — 2007-12-03](https://www.ema.europa.eu/en/medicines/human/EPAR/vectibix) | confirmed difference |
| `PR_0216` | TALTZ | 2016 | [Taltz — 2016-04-25](https://www.ema.europa.eu/en/medicines/human/EPAR/taltz) | same year |
| `PR_0287` | KEYTRUDA | 2016 | [Keytruda — 2015-07-17](https://www.ema.europa.eu/en/medicines/human/EPAR/keytruda) | confirmed difference |
