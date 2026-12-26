# Changelog

Append-only. Neueste Änderungen oben. Datumsformat ISO.

## 2026-12-26 — Korpus-Update repariert, Gesetzes-Radar

- Update übersprang vorhandene Dateien: 5.859 Gesetze waren seit April eingefroren. Jetzt wird jedes Gesetz per ETag geprüft, mit täglichem XML-Archiv als Ausweichquelle.
- Parser verlor rund 19 % des amtlichen Wortlauts (Text nach Aufzählungen, Absätze mit Satznummern, Tabellen). Jetzt vollständig, z. B. Strafrahmen in § 224 StGB.
- Änderungsprotokoll je Paragraph seit 13.12.2025 unter `viewer/public/data/changes`, mit Atom-Feeds je Themenpaket.
- `/radar/`: Dokument einfügen, geänderte Paragraphen sehen. Läuft nur im Browser.
- Wochen-Digest liest das Änderungsprotokoll statt `git log` (auf Vercel gibt es kein Git).
- Nicht mehr amtliche Gesetze erhalten eine Statuszeile; Zitate führen zur Nachfolgefassung.

## 2026-05-06 — Sprint 1 (Bao-Pilot, Mai 2026)

- Mandatsart-Checklisten: 11 Mandatsarten mit 108 Pflicht-Unterlagen-Items (Modul A).
- Sachstands-Templates: 32 Vorlagen DE+VI — 8 Stati × Mandant/Mittelsperson × DE/VI (Modul B).
- 8-Stati-Workflow mit validierten Übergängen und Auto-Frist-Berechnung nach § 75 VwVfG.
- TodayWidget mit eigener Eilantrag-Sektion (rote Karte, auto-eskaliert bei Fristdruck).
- OCR Drop-Zone mit Auto-Rename und Checklisten-Integration.
- Aufgaben pro Akte mit Auto-Generierung anhand Mandatsart (Modul D).
- 5-Rollen-Modell: Owner / Paralegal / Assistant / Member / Viewer.
- Akte-Zusammenfassung mit § 14-Tabu-Prompt (verhindert Rechtsrat-Anschein).
- Pro-Dashboard radikal reduziert — kein Status-Noise, Fokus auf heutige Fristen.
- Demo-Akte mit Ein-Klick-Aktivierung und Behörden-DB (17 Berliner Migrationsbehörden).
- Word-Export (.docx) für Recherche-Ergebnisse.

## 2026-04-20

- Favicon: ersetzt ⚖️-Emoji durch § (Hara-ausgerichtet, produktspezifisch).
- Hara-Audit: CTAs entschmückt, Fehlermeldungen spezifisch, Footer Impressum-Niveau.
- Citizen-Footer: Operator (Mikel Ninh, Berlin), Quellcode-Link (MIT), Changelog-Link, Stand-Datum.
- Pro-Footer: Operator, Quellcode-Link (BSL → MIT in 4 Jahren), Changelog-Link, Stand-Datum.
- Pricing: "Wir versprechen mehr" entfernt · "2 Monate gratis" → "10 Monate zahlen, 12 Monate laufen" · Sparkles-Icon aus Tier-Badge entfernt.
- Fehlermeldungen (ProSettings, ProImport, ProResearch, App): "unbekannt" / "Fehler" durch spezifische Server-Antworten ersetzt.
- Sync-Indikator: "Sync-Fehler" → "Sync unterbrochen".
- Delight-Pattern entfernt: 🎉 aus Pro-Eingänge-Leerzustand · ✨ aus Citizen-Erklärungs-Banner · ✅/⭐/🌍/♾️ aus Premium-CTA.
- Premium-CTA: "Kommt bald — Warteliste beitreten" → "Warteliste: E-Mail an hi@gitlaw.app".
- Copy-Bestätigungen: "Kopiert!" / "Link kopiert!" → "Brief ist in der Zwischenablage." / "Link ist in der Zwischenablage.".
- ProSettings: CTA-Präfix "Jetzt" gestrichen.
