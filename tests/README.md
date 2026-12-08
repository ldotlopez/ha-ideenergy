# Tests

```bash
uv sync
uv run pytest
```

The tests never reach the i-DE API. `conftest.py` replaces `ideenergy.Client` in
every test, and `pytest-homeassistant` blocks internet sockets.

Notes for new tests:

- Fixtures that need the recorder (`integration`, `recorder_mock`) must be listed
  before `hass` in the test arguments.
- Known bugs are marked `xfail(strict=True)`. Remove the mark when fixing one.
- `pytest-homeassistant` is versioned like Home Assistant: upgrade both together.
