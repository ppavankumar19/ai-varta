# AI Varta

AI news collector that posts a daily digest to Telegram.

The project lives in [`ai-news-agent/`](ai-news-agent/):

- [`ai-news-agent/README.md`](ai-news-agent/README.md): quickstart, commands, troubleshooting
- [`ai-news-agent/docs/scope.md`](ai-news-agent/docs/scope.md): goals, sources, phases, success criteria
- [`ai-news-agent/docs/implementation.md`](ai-news-agent/docs/implementation.md): architecture, deployment, security

```bash
cd ai-news-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt && pip install -e .
pytest -q
```
