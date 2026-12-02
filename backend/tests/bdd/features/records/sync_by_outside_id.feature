@endpoint:records.external
Feature: Save records by their ID in an outside system
  An integration that keeps CrudKit in step with another system (billing, a
  webshop, an old CRM) can address a record by the ID that system gives it.
  Saving under that ID updates the linked record, or creates one and links it
  when there is none yet, so a sync never needs to look a record up first and
  never makes duplicates. The same permissions and field rules apply as when
  the record is created or edited any other way.

  Background:
    Given Alice can view, add and change customers

  Rule: Saving under an outside ID creates the record the first time and updates it after

    Scenario: Saving under a new outside ID creates the record and links it
      When Alice saves the customer known as "42" in the "billing" system with:
        | name   | Initech |
        | status | active  |
      Then a new customer "Initech" is created
      And "42" in the "billing" system is linked to "Initech"
      And Alice is recorded as the creator of "Initech"
      And the latest change to "Initech" is a creation

    Scenario: Saving under a linked outside ID updates that record
      Given a customer "Acme" with status "active"
      And "Acme" is linked to "42" in the "billing" system
      When Alice saves the customer known as "42" in the "billing" system with:
        | name   | Acme Corp |
        | status | churned   |
      Then "Acme" is updated
      And "Acme" has name "Acme Corp"
      And "Acme" has status "churned"
      And Alice is recorded as the last editor of "Acme"

    Scenario: Saving the same values again changes nothing and logs nothing
      Given a customer "Acme" with status "active"
      And "Acme" is linked to "42" in the "billing" system
      When Alice saves the customer known as "42" in the "billing" system with:
        | name   | Acme Corp |
        | status | active    |
      And Alice saves the customer known as "42" in the "billing" system with:
        | name   | Acme Corp |
        | status | active    |
      Then "Acme" is updated
      And the change log of "Acme" has 1 entry

    Scenario: The same ID in another outside system is another record
      Given a customer "Acme"
      And "Acme" is linked to "42" in the "billing" system
      When Alice saves the customer known as "42" in the "webshop" system with:
        | name | Globex |
      Then a new customer "Globex" is created
      And looking up customer "42" in the "billing" system finds "Acme"
      And looking up customer "42" in the "webshop" system finds "Globex"

    Scenario: A record linked to an outside ID that was deleted is replaced by a new one
      Given a customer "Acme"
      And "Acme" is linked to "42" in the "billing" system
      And Alice can delete customers
      And Alice deleted "Acme"
      When Alice saves the customer known as "42" in the "billing" system with:
        | name | Acme Again |
      Then a new customer "Acme Again" is created
      And "42" in the "billing" system is linked to "Acme Again"
      And "Acme" is deleted

  Rule: Saving the whole record needs every required field, changing only needs the fields that change

    Scenario: Saving a linked record without a required field is refused
      Given a customer "Acme" with status "active"
      And "Acme" is linked to "42" in the "billing" system
      When Alice saves the customer known as "42" in the "billing" system with:
        | status | churned |
      Then it is rejected with "This field is required."
      And "Acme" still has status "active"

    Scenario: Changing a linked record leaves the fields it does not send as they were
      Given a customer "Acme" with:
        | status | active         |
        | email  | info@acme.test |
      And "Acme" is linked to "42" in the "billing" system
      When Alice changes the customer known as "42" in the "billing" system with:
        | status | churned |
      Then "Acme" is updated
      And "Acme" has status "churned"
      And "Acme" still has email "info@acme.test"

    Scenario: Changing under a new outside ID still needs every required field
      When Alice changes the customer known as "42" in the "billing" system with:
        | status | churned |
      Then it is rejected with "This field is required."
      And looking up customer "42" in the "billing" system finds nothing

    Scenario: Changing under a new outside ID creates the record
      When Alice changes the customer known as "42" in the "billing" system with:
        | name | Initech |
      Then a new customer "Initech" is created
      And "42" in the "billing" system is linked to "Initech"

  Rule: A record can be opened by its outside ID

    Scenario: Opening a record by its outside ID
      Given a customer "Acme"
      And "Acme" is linked to "42" in the "billing" system
      When Alice opens the customer known as "42" in the "billing" system
      Then the record shown is "Acme"

    Scenario: An outside ID that is not linked is not found
      When Alice opens the customer known as "42" in the "billing" system
      Then it is not found

  Rule: The same permissions and field rules apply as to any other write

    Scenario: Creating a record by outside ID needs permission to add
      Given Bob can view and change customers
      When Bob saves the customer known as "42" in the "billing" system with:
        | name | Initech |
      Then it is forbidden
      And looking up customer "42" in the "billing" system finds nothing

    Scenario: Updating a record by outside ID needs permission to change
      Given Bob can view and add customers
      And a customer "Acme"
      And "Acme" is linked to "42" in the "billing" system
      When Bob saves the customer known as "42" in the "billing" system with:
        | name | Acme Corp |
      Then it is forbidden
      And "Acme" still has name "Acme"

    Scenario: A record hidden by a rule is not found and not duplicated
      Given Bob can view, add and change customers
      And people may only get customers with status "active"
      And a customer "Globex" with status "churned"
      And "Globex" is linked to "42" in the "billing" system
      When Bob saves the customer known as "42" in the "billing" system with:
        | name | Globex Inc |
      Then it is not found
      And looking up customer "42" in the "billing" system finds "Globex"
      And "Globex" still has name "Globex"

    Scenario: A record the person may see but not change by a rule is forbidden
      Given Bob can view, add and change customers
      And people may only change the customers they are the owner of
      And a customer "Acme"
      And "Acme" is linked to "42" in the "billing" system
      When Bob changes the customer known as "42" in the "billing" system with:
        | name | Acme Corp |
      Then it is forbidden
      And "Acme" still has name "Acme"

    Scenario: A field the person may not change is refused
      Given only some people may change the email of customers
      And a customer "Acme" with email "legal@acme.test"
      And "Acme" is linked to "42" in the "billing" system
      When Alice changes the customer known as "42" in the "billing" system with:
        | email | alice@acme.test |
      Then it is rejected with "You may not change this field."
      And "Acme" still has email "legal@acme.test"

    Scenario: A new record is held to the rules of fields that depend on other fields
      Given Alice can view, add and change deals
      When Alice saves the deal known as "D-7" in the "webshop" system with:
        | name  | Big deal |
        | stage | lost     |
      Then it is rejected with "Lost reason is required when stage is Lost."
      And looking up deal "D-7" in the "webshop" system finds nothing
