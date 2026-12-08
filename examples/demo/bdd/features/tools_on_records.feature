Feature: Tools on a record's page
  A tool made for a kind of record is offered on every such record and starts
  from it: on a tab of the record's page, or on a page of its own.

  Background:
    Given Alice is signed in
    And a book "Quoted" with author "Italo Calvino"

  Scenario: A tool is a tab on the record's page
    When Alice opens the "Pricing calculator" tab of "Quoted"
    Then the calculator starts from the book "Quoted"

  Scenario: A tool opens on a page of its own from the record's menu
    When Alice opens the actions menu of "Quoted"
    And she picks "Open Pricing calculator" from the menu
    Then the calculator starts from the book "Quoted"
    And she sees the link "Quoted"

  Scenario: A change made on the record's tab is confirmed there
    When Alice opens the "Pricing calculator" tab of "Quoted"
    And she asks the calculator to save "Tab quote"
    And she confirms the calculator change
    Then the calculator reports the saved quote "Tab quote"

  Scenario: A tool opened from the sidebar starts from no record
    When Alice opens the pricing calculator
    Then the calculator does not start from the book "Quoted"
