# AC#14: Without --host, the service accepts connections on 127.0.0.1 only.
from unittest.mock import patch

from pulseboard.__main__ import main


def test_main_without_host_passes_127_0_0_1_to_uvicorn(tmp_path):
    db = str(tmp_path / "pulseboard.db")
    with patch("uvicorn.run") as run:
        main(["--db", db])
    assert run.called
    assert run.call_args.kwargs.get("host") == "127.0.0.1"
