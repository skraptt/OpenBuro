# Deutschland (de)

OpenBüro jurisdiction pack. Status: **v0, Entwurf**. Every deadline computation shows
a warning until the steps below are done.

## Contents

- **Feiertage** (`calendar.py`): bundesweite und Landesfeiertage, berechnet (auch die
  von Ostern abhängigen). `region` ist das Kürzel des Landes (`BY`, `NW`, …; auch
  `DE-BY` oder `Bayern`). Feiertage, die nur in Teilen eines Landes gelten
  (Fronleichnam in Teilen von SN/TH, Mariä Himmelfahrt in Bayern, Augsburger
  Friedensfest), werden nicht gezählt, aber gewarnt. Es gibt keine Gerichtsferien.
- **Fristen** (`deadlines.py`): ZPO (Berufung, Berufungsbegründung, Revision,
  Revisionsbegründung, Einspruch gegen Versäumnisurteil und Vollstreckungsbescheid,
  Widerspruch gegen Mahnbescheid, sofortige Beschwerde, Verteidigungsanzeige), ArbGG
  (Berufung, Begründung), KSchG § 4, StPO (Berufung, Revision, Einspruch gegen
  Strafbefehl) und VwGO § 74. Gezählt wird nach § 222 ZPO / §§ 187 ff. BGB / §§ 42 f. StPO
  mit den Feiertagen des Landes. Ohne Land werden nur bundesweite Feiertage gezählt
  (frühere Frist) und es wird gewarnt.
- **Erkennung** (`classify.py`): Aktenzeichen (`2 O 123/26`, `VIII ZR 12/25`,
  `123 Js 456/26`, …), Gerichte (auch `LG Köln`, `LANDGERICHT KÖLN`), Dokumenttypen.
- **Schwärzung** (`redaction.py`): Steuer-ID und Sozialversicherungsnummer (mit
  Prüfziffer) sowie nationale Telefonnummern.

## Not yet

- **beA** as a source: there is no open interface; documents arrive by upload or
  forwarding for now.
- **Zustellungsdatum**: served on the day the lawyer signs the eEB (§ 173 Abs. 3 ZPO),
  which only the lawyer knows. The pack makes no guess.
- **Legislation server**: none yet.

## Checklist

- [x] holidays from the law that sets them, regional variants (cited in `calendar.py`);
- [x] deadline rules with `legal_basis`, `source_url` and hand-computed examples;
- [x] counting explained step by step; the earlier date with a warning where the law
      leaves room (no Land given, partial holidays);
- [ ] **rule texts compared with gesetze-im-internet.de** (not reachable from the
      development environment so far);
- [ ] each rule checked by a lawyer admitted in Germany (`verified_by`, `verified_on`);
- [x] tests with synthetic documents only (`tests/test_de_pack.py`);
- [x] `uv run python -m core.packs.conformance` passes.
