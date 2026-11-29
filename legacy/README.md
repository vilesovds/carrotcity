# legacy — ранние черновики

Оставлены как история разработки (разделы 1–12 в `AGENTS.md`). **Не использовать**:
в них тапы по координатам, нет проверок типа задания и не учитываются текущие
экраны Ozon.

| Файл | Что это |
|---|---|
| `nav_explore.py`, `nav_luk_v2.py` | первые попытки дойти до «Лукошка» |
| `spins_explore.py` | спиннер через a11y (зависел на нестабильном дампе) |
| `spins_v1_broken.sh`, `spins_v2_broken.py`, `spins_v2b.sh` | варианты спинов до OCR |
| `run_spins.sh` | keep-alive + прогон спинов (историческое) |
| `visit_tasks_vision.py` | тапал первую карточку без проверки типа задания — именно этот баг закрыт тремя фильтрами в `scripts/visit_tasks.py` |

Рабочие версии: `scripts/daily.py`, `scripts/visit_tasks.py`,
`scripts/spin_lukoshko.py`.
