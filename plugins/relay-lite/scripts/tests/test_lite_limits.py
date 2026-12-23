"""The limits of the plan. To raise one, a person must change this test."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lite_run as lr  # noqa: E402

PLUGIN = Path(__file__).resolve().parents[2]
MAX_PROMPT_WORDS = 3500
AGENTS = sorted(PLUGIN.glob("agents/*.md"))
SKILLS = sorted(PLUGIN.glob("skills/*/SKILL.md"))


def frontmatter(path):
    return path.read_text(encoding="utf-8").split("---")[1]


class LimitTests(unittest.TestCase):
    def test_four_agents_four_skills_and_no_hooks(self):
        self.assertEqual(len(AGENTS), 4, AGENTS)
        self.assertEqual(len(SKILLS), 4, SKILLS)
        self.assertFalse((PLUGIN / "hooks").exists())

    def test_the_prompts_stay_small(self):
        words = sum(len(path.read_text(encoding="utf-8").split()) for path in AGENTS + SKILLS)

        self.assertLessEqual(words, MAX_PROMPT_WORDS)


class PromptTests(unittest.TestCase):
    def test_every_agent_that_the_script_names_exists(self):
        self.assertEqual({path.stem for path in AGENTS}, set(lr.AGENTS.values()))

    def test_every_agent_preloads_the_rules(self):
        for path in AGENTS:
            with self.subTest(agent=path.stem):
                self.assertIn("skills:\n  - rules\n", frontmatter(path))

    def test_an_agent_can_preload_the_rules_skill(self):
        rules = frontmatter(PLUGIN / "skills" / "rules" / "SKILL.md")

        self.assertIn("user-invocable: false", rules)
        self.assertNotIn("disable-model-invocation", rules)

    def test_the_planner_and_the_reviewer_cannot_edit(self):
        for name in ("planner", "reviewer"):
            tools = frontmatter(PLUGIN / "agents" / f"{name}.md").split("tools:")[1].split("\n")[0]
            self.assertNotIn("Edit", tools)


if __name__ == "__main__":
    unittest.main()
