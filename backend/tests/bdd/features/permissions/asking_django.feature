Feature: Asking Django whether someone may use a record
  Project code outside CrudKit, such as a template, the admin or a custom
  page, can ask Django whether a person may view, change or delete one
  record. Once the project turns this on, Django answers with the same rules
  the app applies: the person's permissions, the rules on which
  records they may see, and owner access.

  Background:
    Given the project lets Django answer for single records
    And Alice can view customers
    And a customer "Acme" with status "active"
    And a customer "Globex" with status "churned"
    And a topic "Billing"

  Scenario: Django follows the person's permissions
    Then Django lets Alice view "Acme"
    And Django does not let Alice change "Acme"

  Scenario: Django follows the rules on which records a person may see
    Given people may only get customers with status "active"
    Then Django lets Alice view "Acme"
    And Django does not let Alice view "Globex"

  Scenario: Django follows owner access
    Given Bob is a user without any permissions
    And people may view and change the customers they created without a permission
    And Bob owns a customer "Initech"
    Then Django lets Bob change "Initech"
    And Django does not let Bob change "Acme"
    And Django does not let Bob delete "Initech"

  Scenario: Superusers may do anything with any record
    Given Dave is a superuser
    And people may only get customers with status "active"
    Then Django lets Dave change and delete "Globex"

  Scenario: A permission of another record type says nothing about the record
    Given Alice can view topics
    Then Django does not let Alice view "Acme" when asked about topics
