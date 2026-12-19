import unittest

import agent


class AgentHandleRequestTests(unittest.TestCase):
    def test_help(self):
        self.assertIn("Quota Router", agent.handle_request("help"))

    def test_routes_past_exhausted_engine(self):
        reply = agent.handle_request(
            "Route a build task: write a landing page. copilot is zero, fcc is free.")
        self.assertIn("Routed to: fcc", reply)
        self.assertIn("verification passed", reply)

    def test_falsedone_fails_over_and_verifies(self):
        reply = agent.handle_request(
            "Route a build task and simulate falsedone: copilot free, fcc free.")
        self.assertIn("caught as falsedone", reply)
        self.assertIn("Failed over automatically to: fcc", reply)
        self.assertIn("verification passed", reply)

    def test_no_free_engine_waits_honestly(self):
        reply = agent.handle_request(
            "Route a research task: compare prices. copilot zero, fcc zero, "
            "agy zero, ember zero, gemini zero.")
        self.assertIn("Waiting: no free suitable engine", reply)
        self.assertIn("Recheck at", reply)

    def test_embedded_hosted_path_matches(self):
        reply = agent.handle_request(
            "Route a build task and simulate falsedone: copilot free, fcc free.",
            use_router=False)
        self.assertIn("Failed over automatically to: fcc", reply)
        self.assertIn("verification passed", reply)

    def test_status(self):
        self.assertIn("copilot: free", agent.handle_request("status"))


if __name__ == "__main__":
    unittest.main()
