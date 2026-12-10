import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = (ROOT / "frontend" / "site-common.conf", ROOT / "frontend" / "nginx.dev.conf")
LOCATION = re.compile(r"(?ms)^    location (?P<match>[^\n{]+)\{\n(?P<body>.*?)^    \}$")
HEADER = "proxy_set_header X-FilamentHub-Client-IP $remote_addr;"


class NginxClientIpContractTest(unittest.TestCase):
    """The backend believes this header whenever the request comes from nginx.

    nginx passes a client's own headers through unless a location overwrites
    them, so one proxying location without the header let anyone name their own
    address there: past rate limits, and into another country's region.
    """

    def test_every_proxied_location_overwrites_the_client_ip(self) -> None:
        for config in CONFIGS:
            locations = list(LOCATION.finditer(config.read_text(encoding="utf-8")))
            proxied = [location for location in locations if "proxy_pass" in location.group("body")]
            self.assertGreater(len(proxied), 5, config.name)
            for location in proxied:
                with self.subTest(config=config.name, location=location.group("match").strip()):
                    self.assertIn(HEADER, location.group("body"))


if __name__ == "__main__":
    unittest.main()
