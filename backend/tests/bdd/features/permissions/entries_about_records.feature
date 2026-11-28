@endpoint:records.list @type:CHG @type:FEI @type:EXT @type:WLG
Feature: Change logs, notes, external ids and work logs follow the record they are about
  The change log keeps old and new values, notes say what happened, and work
  logs and external ids tell who worked on what. Someone who may not see a
  record may not read any of these about it either, even when they may read
  change logs or notes in general.

  Background:
    Given Alice can view customers
    And Alice can view change logs
    And Alice can view feed items
    And Alice can view external objects
    And Alice can view work logs
    And a customer "Acme" with status "active"
    And a customer "Globex" with status "churned"
    And a ticket "Broken printer"
    And "Acme", "Globex" and "Broken printer" each have a change, a note, an external id and a work log

  Scenario Outline: Only entries about the types a person may view are listed
    When Alice looks at the list of <entries>
    Then the list is about "Acme" and "Globex"

    Examples:
      | entries          |
      | change logs      |
      | feed items       |
      | external objects |
      | work logs        |

  Scenario Outline: The rules on which records a person may see narrow their entries too
    Given people may only get customers with status "active"
    When Alice looks at the list of <entries>
    Then the list is about "Acme"

    Examples:
      | entries          |
      | change logs      |
      | feed items       |
      | external objects |
      | work logs        |

  Scenario: An entry about a record the person may not see can't be opened either
    Given people may only get customers with status "active"
    When Alice opens the change log entry about "Globex"
    Then it is not found

  Scenario: Someone who only sees the records they created only sees entries about those
    Given Bob is a user without any permissions
    And Bob can view change logs
    And people may view and change the customers they created without a permission
    And Bob owns a customer "Initech"
    And "Initech" each have a change, a note, an external id and a work log
    When Bob looks at the list of change logs
    Then the list is about "Initech"

  Scenario: Entries about a removed record whose type has rules are for superusers only
    Given people may only get customers with status "active"
    And "Acme" was removed from the database
    And Dave is a superuser
    When Alice looks at the list of change logs
    Then the list is about nothing
    When Dave looks at the list of change logs
    Then the list is about "Acme", "Globex" and "Broken printer"

  Scenario: Entries about a removed record whose type has no rules stay listed
    Given "Acme" was removed from the database
    When Alice looks at the list of change logs
    Then the list is about "Acme" and "Globex"

  Scenario: An entry about no record is for superusers only
    Given a change was logged about no record
    And Dave is a superuser
    When Alice looks at the list of change logs
    Then the list leaves out the change about no record
    When Dave looks at the list of change logs
    Then the list includes the change about no record
