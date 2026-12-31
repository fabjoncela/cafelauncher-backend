"""The health consumer requires the actual host UID of its separate publisher."""
from pathlib import Path
import unittest


class HealthConsumerUnitTests(unittest.TestCase):
    def test_exact_consumer_only_template_keeps_host_identity(self):
        template = Path(__file__).with_name("cafe-home-notification-health-consume.service.in").read_text(encoding="utf-8")
        self.assertEqual(template.count("@PUBLISHER_UID@"), 1)
        rendered = template.replace("@PUBLISHER_UID@", "1234")
        self.assertEqual(rendered.splitlines(), [
            "[Unit]", "Description=Cafe Home optional notification component",
            "[Service]", "Type=oneshot",
            "ExecStart=/usr/bin/python3 -I %h/.local/lib/cafe-home-remote/backend_health_alerts.py consume "
            "--projection /var/lib/cafelauncher-health/status.json --publisher-uid 1234 "
            "--state-db %h/.local/state/cafe-home-remote/notifications/health.sqlite3 "
            "--notification-db %h/.local/state/cafe-home-remote/notifications/outbox.sqlite3",
            "TimeoutStartSec=15", "NoNewPrivileges=yes", "PrivateTmp=no", "UMask=0077",
        ])
        self.assertNotIn("PrivateTmp=yes", rendered)
        self.assertNotIn("PrivateUsers=yes", rendered)


if __name__ == "__main__":
    unittest.main()
