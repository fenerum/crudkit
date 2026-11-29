@command:crudkit_skill
Feature: Teach a project's coding agent how CrudKit works
  Developers who build on CrudKit write its skill into their project, so coding
  agents such as Claude Code follow CrudKit's conventions: what it generates,
  how to add a record type, and the mistakes to avoid. The skill comes with the
  installed version, so it describes what the project actually runs.

  Background:
    Given a project folder without a CrudKit skill

  Scenario: The skill is written where Claude Code looks for skills
    When an operator runs "crudkit_skill"
    Then the command reports "Wrote .claude/skills/crudkit/SKILL.md (crudkit "
    And the project has the installed version's CrudKit skill in ".claude/skills"

  Scenario: Running it again replaces an outdated skill
    Given the project has an outdated CrudKit skill in ".claude/skills"
    When an operator runs "crudkit_skill"
    Then the project has the installed version's CrudKit skill in ".claude/skills"

  Scenario: Another agent's skills folder can be chosen
    When an operator runs "crudkit_skill --dir .agents/skills"
    Then the project has the installed version's CrudKit skill in ".agents/skills"
    And the project has no CrudKit skill in ".claude/skills"
