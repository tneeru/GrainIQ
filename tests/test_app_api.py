import json
import os
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import app
from llm_analysis import LLMProviderError


class PurchaseAnalysisApiTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.GrainIQHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def post_analysis(self, authorization=None):
        headers = {"Content-Type": "application/json"}
        if authorization:
            headers["Authorization"] = authorization
        request = Request(
            f"{self.url}/api/v1/purchase-analyses/llm",
            data=json.dumps({"quoted_price": 21000}).encode(),
            headers=headers,
        )
        return urlopen(request)

    def test_health_endpoint_is_available_for_host_health_checks(self):
        with urlopen(f"{self.url}/healthz") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())["status"], "ok")

    def test_llm_analysis_route_returns_json_report(self):
        with patch.object(app, "analyze_llm_purchase", return_value={"decision": "BUY"}):
            with self.post_analysis() as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read()), {"decision": "BUY"})

    def test_provider_failure_is_reported_as_service_unavailable(self):
        with patch.object(
            app,
            "analyze_llm_purchase",
            side_effect=LLMProviderError("Ollama is not running."),
        ):
            with self.assertRaises(HTTPError) as error:
                self.post_analysis()
        self.assertEqual(error.exception.code, 503)
        self.assertEqual(json.loads(error.exception.read()), {"error": "Ollama is not running."})

    def test_invite_code_protects_analysis_route(self):
        token = "t" * 40
        with patch.dict(os.environ, {
            "GRAINIQ_REQUIRE_AUTH": "true",
            "GRAINIQ_ACCESS_TOKEN": token,
        }):
            with self.assertRaises(HTTPError) as error:
                self.post_analysis()
            self.assertEqual(error.exception.code, 401)
            with patch.object(app, "analyze_llm_purchase", return_value={"decision": "BUY"}):
                with self.post_analysis(f"Bearer {token}") as response:
                    self.assertEqual(response.status, 200)
                    self.assertEqual(json.loads(response.read()), {"decision": "BUY"})

    def test_auth_fails_closed_without_a_configured_invite_code(self):
        with patch.dict(os.environ, {
            "GRAINIQ_REQUIRE_AUTH": "true",
            "GRAINIQ_ACCESS_TOKEN": "",
        }):
            with self.assertRaises(HTTPError) as error:
                self.post_analysis()
        self.assertEqual(error.exception.code, 503)


if __name__ == "__main__":
    unittest.main()
