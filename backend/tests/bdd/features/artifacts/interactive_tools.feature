@endpoint:artifacts-list @endpoint:artifacts-detail @endpoint:artifacts-call @endpoint:artifacts-prepare-form
Feature: Interactive tools supplied by the project
  People use custom calculators and forms with the data they may access.
  Changes require confirmation and are checked again before they run.

  Background:
    Given interactive customer tools are configured
    And Alice can view and change customers
    And a customer "Acme"

  Scenario: Only accessible tools are offered
    Given Bob is a user without any permissions
    When Bob lists interactive tools
    Then no interactive tools are offered

  Scenario: Tools require signing in
    When a visitor lists interactive tools
    Then it requires signing in

  Scenario: People can open an accessible tool
    When Alice opens the customer tool
    Then the interactive customer tool is shown

  Scenario: An inaccessible tool cannot be opened directly
    Given Bob is a user without any permissions
    When Bob opens the customer tool
    Then it is not found

  Scenario: Tools say which records they are offered on
    When Alice lists interactive tools
    Then the customer tool is offered on customer records

  Scenario: A tool opened from a record is told which record
    When Alice opens the customer tool for "Acme"
    Then the tool is told it was opened for "Acme"

  Scenario: A tool is not opened for a record the person may not see
    Given customers are visible only to their creators in tools
    When Alice opens the customer tool for "Acme"
    Then it is not found

  Scenario: A tool is not opened for a kind of record it was not declared for
    Given Alice can view topics
    And a topic "Pricing"
    When Alice opens the customer tool for "Pricing"
    Then it is not found

  Scenario: Unregistered operations are unavailable
    When Alice calls an unregistered tool operation
    Then it is not found

  Scenario: Tools use current row permissions
    Given customers are visible only to their creators in tools
    And Alice owns a customer "Private account"
    When Alice asks the tool to list customers
    Then the tool lists only "Private account"

  Scenario: Tools cannot look up another person's record
    Given customers are visible only to their creators in tools
    When Alice asks the tool to show "Acme"
    Then it is rejected

  Scenario: Restricted fields stay out of tool results
    Given customer email is restricted in tools
    When Alice asks the tool to show "Acme"
    Then the tool result contains no customer email

  Scenario: Invalid inputs are refused before a handler runs
    When Alice asks the tool to rename "Acme" to an empty name
    Then it is rejected
    And "Acme" still has name "Acme"

  Scenario: Undeclared inputs are refused
    When Alice passes an undeclared input to a tool operation
    Then it is rejected

  Scenario: A write is only prepared until confirmed
    When Alice asks the tool to rename "Acme" to "Renamed"
    Then the tool asks for confirmation of "Rename customer"
    And "Acme" still has name "Acme"

  Scenario: Confirmed changes are attributed and can be undone
    When Alice asks the tool to rename "Acme" to "Renamed"
    And Alice confirms the tool operation
    Then it succeeds
    And "Acme" has name "Renamed"
    And the tool change is audited as Alice
    When Alice undoes that change
    Then "Acme" has name "Acme"

  Scenario: A confirmation cannot authorize changed inputs
    When Alice asks the tool to rename "Acme" to "Renamed"
    And Alice confirms the tool operation with a different name
    Then it is rejected
    And "Acme" still has name "Acme"

  Scenario: Another person cannot use a confirmation
    Given Bob is a superuser
    When Alice asks the tool to rename "Acme" to "Renamed"
    And Bob confirms the tool operation
    Then it is rejected

  Scenario: Another tool cannot use a confirmation
    When Alice asks the tool to rename "Acme" to "Renamed"
    And Alice confirms the operation through another tool
    Then it is rejected

  Scenario: Expired confirmations must be reviewed again
    When Alice asks the tool to rename "Acme" to "Renamed"
    And Alice confirms after the tool confirmation expires
    Then it is rejected

  Scenario: Write permissions are checked again on confirmation
    When Alice asks the tool to rename "Acme" to "Renamed"
    And Alice loses permission to change customers
    And Alice confirms the tool operation
    Then it is forbidden

  Scenario: Access is checked again on subsequent calls
    When Alice opens the customer tool
    And Alice loses permission to view customers
    And Alice asks the tool to list customers
    Then it is not found

  Scenario: A change the record's own rules refuse is explained
    Given customers may not be called "Blocked"
    When Alice asks the tool to rename "Acme" to "Blocked"
    And Alice confirms the tool operation
    Then it is rejected with "Customers may not be called Blocked."
    And "Acme" still has name "Acme"

  Scenario: Failed operations roll back their database changes
    When Alice prepares the broken tool operation for "Acme"
    And Alice confirms the tool operation
    Then the tool reports a failure without integration details
    And "Acme" still has name "Acme"

  Scenario: Preparing a form creates no record
    Given Alice can add customers
    When Alice prepares a customer form called "New account"
    Then the tool prepares the customer form
    And no customer called "New account" was created by the tool

  Scenario: Forms must be declared by the tool
    When Alice asks the tool to prepare an undeclared form
    Then it is forbidden

  Scenario: Preparing forms needs create permission
    When Alice prepares a customer form called "New account"
    Then it is forbidden

  Scenario: A prepared form cannot set restricted fields
    Given Alice can add customers
    And customer email is restricted in tools
    When Alice prepares a customer form with restricted email
    Then it is rejected

  Scenario: A prepared form cannot reference hidden records
    Given Alice can add customers
    And Alice can view topics
    And a topic "Private topic"
    When Alice prepares a customer form related to hidden "Private topic"
    Then it is rejected
