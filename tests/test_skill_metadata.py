import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_MD = REPO_ROOT / "SKILL.md"


class TestSkillSpecification(unittest.TestCase):
    def test_skill_md_exists_with_valid_frontmatter(self):
        self.assertTrue(SKILL_MD.is_file(), "Root SKILL.md must exist for Agent Skill discovery")
        text = SKILL_MD.read_text(encoding="utf-8")
        m = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(m, "SKILL.md must start with YAML frontmatter delimited by ---")
        frontmatter = m.group(1)

        name_match = re.search(r"^name:\s*([a-z0-9-]+)\s*$", frontmatter, re.MULTILINE)
        self.assertIsNotNone(name_match, "SKILL.md frontmatter must declare lowercase hyphenated name")
        self.assertEqual(name_match.group(1), "moto-global-flasher")

        self.assertIn("description:", frontmatter, "SKILL.md frontmatter must declare description")

    def test_skill_md_relative_links_exist(self):
        text = SKILL_MD.read_text(encoding="utf-8")
        links = re.findall(r"\[[^\]]+\]\((\./[^)]+)\)", text)
        self.assertGreater(len(links), 0, "SKILL.md should link to local reference docs")
        for rel in links:
            target = (REPO_ROOT / rel).resolve()
            self.assertTrue(target.is_file(), f"Broken relative link in SKILL.md: {rel}")

    def test_bundled_entrypoint_exists(self):
        self.assertTrue((REPO_ROOT / "moto_flasher.py").is_file())

    def test_llms_txt_exists_with_key_geo_metadata(self):
        llms_txt = REPO_ROOT / "llms.txt"
        self.assertTrue(llms_txt.is_file(), "Root llms.txt should exist for GEO / LLM indexing")
        text = llms_txt.read_text(encoding="utf-8")
        self.assertIn("npx skills add vickwv/moto-global-flasher", text)
        self.assertIn("Legion Y70 2026", text)
        self.assertIn("Motorola Edge 70 Max", text)
        self.assertIn("teleu", text)


if __name__ == "__main__":
    unittest.main()
