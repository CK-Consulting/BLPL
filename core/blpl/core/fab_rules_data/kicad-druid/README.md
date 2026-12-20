# kicad-druid rule files

KiCad custom design rules (`.kicad_dru`) for JLCPCB, PCBWay and the stricter of
the two (`Generic`), copied unchanged from
[Cimos/kicad-druid](https://github.com/Cimos/kicad-druid) at commit
`8af046d6a1839320a360a4b6790ac11eb27a78ae` (2026-09-04). MIT licensed; see
`LICENSE` in this folder.

Do not edit them. Upstream generates them from `capabilities/<FAB>.toml`; to
update, copy the new files over these and change the commit here and in
`fab_rules.SOURCE`. What BLPL adds or leaves out is in `../../fab_rules.py`.
