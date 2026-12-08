@page:/tools/<slug>
Feature: Project-supplied interactive tools
  People calculate book quotes using current catalogue prices.
  They can prepare a form or review and confirm a change without leaving the tool.

  Background:
    Given Alice is signed in
    And Alice opens the pricing calculator

  Scenario: Quantities update the estimate using catalogue prices
    When Alice sets the calculator quantity to 3
    Then the estimate is the current book price times 3

  Scenario: Preparing a quote opens an unsaved form
    When Alice prepares a quote called "Reading group quote"
    Then the form has the name "Reading group quote"
    And the quote "Reading group quote" has not been saved

  Scenario: Cancelling a quote leaves records unchanged
    When Alice asks the calculator to save "Cancelled group quote"
    And Alice cancels the calculator change
    Then the quote "Cancelled group quote" has not been saved

  Scenario: Saving a quote requires confirmation
    When Alice asks the calculator to save "Confirmed group quote"
    Then the quote "Confirmed group quote" has not been saved
    When Alice confirms the calculator change
    Then the calculator reports the saved quote "Confirmed group quote"

  Scenario: A saved quote can be undone from the notification
    When Alice asks the calculator to save "Undone group quote"
    And Alice confirms the calculator change
    And she undoes it from the notification
    Then the quote "Undone group quote" is gone again

  Scenario: Unknown tools are unavailable
    When Alice opens an unknown interactive tool
    Then Alice is told "This tool is unavailable, or you do not have access."
