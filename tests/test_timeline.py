"""Offline checks for both timeline configurations. No Telegram bot required."""

import os
from unittest import TestCase
from unittest.mock import patch

from requests import Response

from twitterapi_io.client import TwitterAPIClient


class TimelineTests(TestCase):
    def setUp(self):
        self.config = {
            "api": {"timeline_provider": "blipbird", "key": "old"},
            "monitoring": {"check_interval_seconds": 120},
        }
        env = patch.dict(os.environ, {"BLIPBIRD_API_KEY": "new"})
        env.start()
        self.addCleanup(env.stop)

    def client(self):
        with patch("twitterapi_io.client.Path.mkdir"):
            client = TwitterAPIClient.from_config(self.config)
        client.save_responses = False
        self.addCleanup(client.session.close)
        return client

    def test_key_alone_does_not_switch(self):
        del self.config["api"]["timeline_provider"]
        client = self.client()
        self.assertEqual(client.BASE_URL, "https://api.twitterapi.io")
        self.assertEqual(client.session.headers["X-API-Key"], "old")

    def test_no_fallback_on_bad_config(self):
        for interval in [0, -1, True, "120"]:
            self.config["monitoring"]["check_interval_seconds"] = interval
            with self.assertRaisesRegex(ValueError, "interval"):
                self.client()
        self.config["monitoring"]["check_interval_seconds"] = 120
        os.environ["BLIPBIRD_API_KEY"] = " "
        with self.assertRaisesRegex(ValueError, "BLIPBIRD_API_KEY"):
            self.client()
        self.config["api"]["timeline_provider"] = "other"
        with self.assertRaisesRegex(ValueError, "timeline_provider"):
            self.client()

    def test_first_page_uses_only_the_selected_key_and_ignores_pin(self):
        del self.config["api"]["key"]
        client = self.client()
        page = {
            "status": "success", "has_next_page": True, "next_cursor": "more",
            "data": {
                "pin_tweet": {"id": "1"},
                "tweets": [{"id": "2", "text": "new", "createdAt": "Tue Dec 10 07:00:30 +0000 2024"}],
            },
        }
        with patch.object(client.session, "get") as get:
            get.return_value.status_code = 200
            get.return_value.json.return_value = page
            latest = client.get_latest_tweet_info("example")
            get.assert_called_once_with(
                "https://api.blipbird.com/twitter/user/last_tweets",
                params={"userName": "example", "cursor": "", "includeReplies": "false"},
                timeout=30, allow_redirects=False)
        self.assertEqual(client.session.headers["X-API-Key"], "new")
        self.assertEqual(latest["url"], "https://x.com/example/status/2")

    def test_empty_page_and_errors_still_space_requests(self):
        client = self.client()
        with patch("twitterapi_io.client.time") as clock, patch.object(client.session, "get") as get:
            clock.monotonic.side_effect = [100, 100, 105, 220, 221, 340]
            response = Response()
            response.status_code = 429
            get.return_value = response
            with self.assertRaisesRegex(Exception, "Rate limit"):
                client.get_user_last_tweets("example")
            response.status_code = 200
            response._content = b'{"status":"success","data":{"tweets":[]}}'
            self.assertIsNone(client.get_latest_tweet_info("another"))
            self.assertIsNone(client.get_latest_tweet_info("example"))
            self.assertEqual([c.args[0] for c in clock.sleep.call_args_list], [115, 119])
            self.assertEqual(get.call_count, 3)

    def test_error_page_and_redirect_never_trigger_another_request(self):
        for status, body in [(302, {}), (200, {"status": "error"}), (200, {"status": "success"})]:
            client = self.client()
            with patch.object(client.session, "get") as get:
                get.return_value.status_code = status
                get.return_value.json.return_value = body
                with self.assertRaises(ValueError):
                    client.get_user_last_tweets("example")
                self.assertFalse(get.call_args.kwargs["allow_redirects"])
                get.assert_called_once()
