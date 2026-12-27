import json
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

    def post_analysis(self):
        request = Request(
            f"{self.url}/api/v1/purchase-analyses/llm",
            data=json.dumps({"quoted_price": 21000}).encode(),
            headers={"Content-Type": "application/json"},
        )
        return urlopen(request)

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


if __name__ == "__main__":
    unittest.main()
