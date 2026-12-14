@endpoint:records.metadata @type:LAY
Feature: Records are shown in their saved layout to everyone who may see them
  An administrator arranges how a record type's pages and forms look by saving
  a layout for it. Everyone who may see those records gets that arrangement,
  also people who may not look at or manage layouts themselves, so a sales rep
  opening a customer sees the same page as the administrator who designed it.

  Background:
    Given Alice can view customers
    And customers are laid out in the rows:
      | name   | status |
      | email  |        |

  Scenario: Someone who may see records but not layouts still gets the layout
    When Alice looks up the description of customers
    Then it succeeds
    And the description lays them out in the rows:
      | name   | status |
      | email  |        |

  Scenario: The layout itself stays out of reach without permission on layouts
    When Alice looks at the list of layouts
    Then it is forbidden

  Scenario: Someone who may not change layouts is not offered to edit it
    When Alice looks up the description of customers
    Then the description does not offer editing the layout

  Scenario: Someone who may change layouts is offered to edit it
    Given Bob can view customers
    And Bob can view and change layouts
    When Bob looks up the description of customers
    Then the description offers editing the layout

  Scenario: Fields the person may not see are left out of the layout
    Given only some people may see the email of customers
    When Alice looks up the description of customers
    Then the description lays them out in the rows:
      | name   | status |

  Scenario: A deleted layout is no longer used
    Given that layout was deleted
    When Alice looks up the description of customers
    Then the description has no saved layout

  Scenario Outline: Without a saved layout, only those who may add layouts are offered to create one
    Given that layout was deleted
    And Bob can view customers
    And Bob can view and add layouts
    When <name> looks up the description of customers
    Then the description <offers> creating a layout

    Examples:
      | name  | offers         |
      | Alice | does not offer |
      | Bob   | offers         |

  Scenario: Someone who may not see the records gets no layout either
    Given Carol can view layouts
    When Carol looks up the description of customers
    Then it is forbidden
