from importlib.metadata import version
from pathlib import Path

from django.core.management.base import BaseCommand

SKILL = Path(__file__).resolve().parents[2] / "skills" / "crudkit" / "SKILL.md"


class Command(BaseCommand):
    help = "Write the installed CrudKit version's skill for coding agents (such as Claude Code) into the project"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dir", default=".claude/skills", help="The agent's skills folder to write into (default: .claude/skills)"
        )

    def handle(self, *args, **options):
        target = Path(options["dir"]) / "crudkit" / "SKILL.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(SKILL.read_text())
        self.stdout.write(f"Wrote {target} (crudkit {version('crudkit')})")
