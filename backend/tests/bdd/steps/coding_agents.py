"""CrudKit's skill for coding agents, written into a project's folder.

- `Given a project folder without a CrudKit skill`: commands run in an empty folder
- `Given the project has an outdated CrudKit skill in ".claude/skills"`
- `Then the project has the installed version's CrudKit skill in ".claude/skills"`
- `Then the project has no CrudKit skill in ".claude/skills"`
"""

from pathlib import Path

from pytest_bdd import given, then

from crudkit.management.commands.crudkit_skill import SKILL
from tests.bdd.world import phrase


def _skill(folder: str) -> Path:
    return Path(folder) / "crudkit" / "SKILL.md"


@given(phrase("a project folder without a CrudKit skill"))
def an_empty_project_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


@given(phrase('the project has an outdated CrudKit skill in "{folder:Q}"'))
def an_outdated_skill(folder):
    _skill(folder).parent.mkdir(parents=True)
    _skill(folder).write_text("An old version of the skill.")


@then(phrase('the project has the installed version\'s CrudKit skill in "{folder:Q}"'))
def has_the_installed_skill(folder):
    assert _skill(folder).read_text() == SKILL.read_text()


@then(phrase('the project has no CrudKit skill in "{folder:Q}"'))
def has_no_skill(folder):
    assert not _skill(folder).exists()
