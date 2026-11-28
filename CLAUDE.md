# QuantPilot Pro: notes for AI assistants

- **Adding or changing a trading strategy:** use the `add-strategy` skill (`.claude/skills/add-strategy/SKILL.md`), which follows `docs/ADDING_STRATEGIES.md`. The user describes the strategy in plain English (a Strategy Brief in `docs/strategies/`). Ask about ambiguous rules before writing code, and follow the guide's "AI checklist".
- Never weaken the AEGIS risk checks (`backend/core/risk.py`), enable live trading, or edit `.env` as part of strategy work.
- Run tests with `python -m pytest`. Start the app with `python run.py` (UI at http://localhost:5173, API at http://127.0.0.1:8765).


---

📡 daily picks: [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
