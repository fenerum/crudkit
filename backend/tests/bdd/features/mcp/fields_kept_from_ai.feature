@check:crudkit.E006
Feature: Fields no AI may get
  Some data, such as a person's national ID number, may be seen by HR in the
  app but must never reach a language model. A project names such fields,
  and MCP clients, the in-app assistant and agents never get them, whatever
  the person they act for may see. People still see them in the app.

  Background:
    Given Alice is a superuser
    And a customer "Acme" with email "ceo@acme.test"
    And no AI may get the email of customers

  Rule: MCP clients never get the field

    Scenario: Records are read without the field
      When an MCP client acting for Alice opens "Acme"
      Then the client is not shown the email
      When an MCP client acting for Alice lists customers
      Then the client is not shown the email

    Scenario: The description of the type leaves the field out
      When an MCP client acting for Alice describes customers
      Then the client may not write "email"
      And the client may not filter on "email"

    Scenario: The client can't filter, search or sort by the field
      When an MCP client acting for Alice lists customers with email "ceo@acme.test"
      Then the client is refused with "Unknown filter(s): ['email']"
      When an MCP client acting for Alice searches for "ceo@acme"
      Then the client is told "No results found"
      When an MCP client acting for Alice calls "list_records" with:
        | type     | customer |
        | order by | email    |
      Then the client is refused with "Cannot order by 'email'"

    Scenario: The client can't group by the field
      When an MCP client acting for Alice calls "aggregate_records" with:
        | type     | customer |
        | group by | email    |
      Then the client is refused with "Cannot group by 'email'"

    Scenario: The client can't write the field
      Given the server lets MCP clients write directly
      And Alice connected an MCP client with write access
      When an MCP client acting for Alice updates "Acme" with:
        | email | other@acme.test |
      Then the client is refused with "Unknown or read-only field(s): ['email']"
      And "Acme" still has email "ceo@acme.test"

    Scenario: People still see the field in the app
      When Alice looks at "Acme"
      Then the record shown has the email "ceo@acme.test"

  Rule: The assistant and agents never get the field

    Background:
      Given Alice is looking at "Acme"

    Scenario Outline: The assistant reads the record without the field
      When the assistant calls <tool>
      Then the assistant is not told "ceo@acme.test"

      Examples:
        | tool            |
        | get_object      |
        | describe_object |

    Scenario: The assistant can't propose a value for the field
      When the assistant calls propose_patch with:
        | set email | other@acme.test |
      Then the assistant is refused with "email"
      And the assistant has proposed nothing

    Scenario: The assistant does not see what is typed into the field
      Given Alice has a new customer form open with:
        | name  | Delta            |
        | email | ceo@delta.test   |
      When the assistant reads the screen
      Then the assistant sees "Delta"
      And the assistant does not see "ceo@delta.test"

  Rule: The project's declaration is checked

    Scenario: Naming a field the type doesn't have is reported before the project starts
      Given no AI may get the colour of customers
      When the record types are checked
      Then the record type check fails with "crudkit.E006" saying "names 'colour', which is not a field of the model"
