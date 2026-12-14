@endpoint:records.permissions
Feature: See who has access to a record
  Before writing something sensitive on a record, the person editing it wants
  to know who else will read it. The Permissions tab, next to History, lists
  everyone who may see the record, what each of them may do with it and why:
  being a superuser, a group they are in, a permission of their own or having
  created it. It follows the same rules as the rest of the app, so it never
  lists someone who could not actually open the record.

  Background:
    Given Alice is a superuser
    And Bob can view and change customers
    And Carol is a user without any permissions
    And Dave is a user without any permissions
    And Dave is in the group "Sales"
    And the group "Sales" can view customers
    And a customer "Acme" with status "active"

  Scenario: The list names everyone who may see the record, what they may do and why
    When Bob looks at who has access to "Acme"
    Then it succeeds
    And the people with access are:
      | person | may                      | because                |
      | Alice  | view, change and delete  | a superuser            |
      | Bob    | view and change          | their own permission   |
      | Dave   | view                     | the group "Sales"      |

  Scenario: People without any permission for the record type are left out
    When Bob looks at who has access to "Acme"
    Then Carol is not among the people with access

  Scenario: People who are inactive are left out
    Given Dave is inactive
    When Bob looks at who has access to "Acme"
    Then Dave is not among the people with access

  Scenario: People a rule keeps from the record are left out
    Given people may only get customers with status "active"
    And a customer "Oldco" with status "churned"
    When Alice looks at who has access to "Oldco"
    Then the people with access are:
      | person | may                      | because     |
      | Alice  | view, change and delete  | a superuser |

  Scenario: A rule that allows reading but not changing shows as view only
    Given people may only change the customers they are the owner of
    When Alice looks at who has access to "Acme"
    Then Bob may only view "Acme" according to the people with access

  Scenario: The person who created a record has access as its creator
    Given people may view and change the customers they created without a permission
    And Carol owns a customer "Carolco"
    When Carol looks at who has access to "Carolco"
    Then it succeeds
    And Carol may view and change "Carolco" because they created it, according to the people with access

  Scenario: Seeing who has access needs permission to change the record
    When Dave looks at who has access to "Acme"
    Then it is forbidden with "You may not see who has access to this record."

  Scenario: Seeing who has access needs permission to see the record
    When Carol looks at who has access to "Acme"
    Then it is forbidden

  Rule: Restricted fields and activity show who may see or change them

    Scenario: The list says for each person whether they may change, only see, or not see a field
      Given only some people may see the email of customers
      And the group "Sales" may see the email of customers
      And Bob may change the email of customers
      When Alice looks at who has access to "Acme"
      Then for the email the people with access read:
        | person | access     |
        | Alice  | can change |
        | Bob    | can change |
        | Dave   | can see    |

    Scenario: A field only some people may change shows as read-only for the rest
      Given only some people may change the email of customers
      When Alice looks at who has access to "Acme"
      Then for the email the people with access read:
        | person | access     |
        | Alice  | can change |
        | Bob    | can see    |
        | Dave   | can see    |

    Scenario: A field hidden from the person asking is left out
      Given only some people may see the email of customers
      When Bob looks at who has access to "Acme"
      Then the people with access leave out the email

    Scenario: The list says who may read or add to the record's activity
      Given only some people may see the activity of customers
      And Bob may add to the activity of customers
      And the group "Sales" may see the activity of customers
      When Alice looks at who has access to "Acme"
      Then for the activity the people with access read:
        | person | access     |
        | Alice  | can change |
        | Bob    | can change |
        | Dave   | can see    |
