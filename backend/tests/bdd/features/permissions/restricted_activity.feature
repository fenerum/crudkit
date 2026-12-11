@check:crudkit.E007
Feature: Only some people may read or add to a record's activity
  Some records are for everyone, but what is written about them is not: the
  company directory lists every employee, while HR's notes on an employee
  ("off sick with stress") are for HR's eyes only. A project marks the activity
  of such a type, and it gets its own permissions, which administrators give
  to groups (roles such as HR) or to people. The record itself stays visible
  to everyone who could see it before; only its notes, other entries and the
  time people tracked on it are hidden or closed for adding, everywhere the
  app, MCP clients and the assistant read or write them.

  Background:
    Given Alice can view and change customers
    And Alice can view, add and change feed items
    And Alice is in the group "HR"
    And Bob can view and change customers
    And Bob can view, add and change feed items
    And Bob can view calls
    And Bob can add calls
    And a customer "Acme" with status "active"
    And a ticket "Broken printer"
    And a note "Off sick" was left on "Acme"
    And a note "Rebooted it" was left on "Broken printer"

  Rule: Activity only some people may see is hidden from the rest

    Background:
      Given only some people may see the activity of customers
      And the group "HR" may add to the activity of customers

    Scenario: Someone without the permission sees the record but not its notes
      When Bob looks at "Acme"
      Then it succeeds
      When Bob looks at the activity of "Acme"
      Then no notes are shown

    Scenario: The notes are left out of the Inbox, while other records' notes stay
      Given Bob can view tickets
      When Bob looks at his Inbox
      Then the notes shown are "Rebooted it"

    Scenario: A person whose group has the permission reads the notes
      When Alice looks at the activity of "Acme"
      Then the notes shown are "Off sick"

    Scenario: A person who may only see the activity reads it but may not add to it
      Given Carol can view customers
      And Carol can view and add feed items
      And Carol may see the activity of customers
      When Carol looks at the activity of "Acme"
      Then the notes shown are "Off sick"
      When Carol leaves the note "Feeling better" on "Acme"
      Then it is forbidden

    Scenario: An MCP client reads no notes for someone without the permission
      When an MCP client acting for Bob opens "Acme"
      Then the client sees 0 notes in the feed
      When an MCP client acting for Alice opens "Acme"
      Then the client sees the note "Off sick" in the feed

    Scenario: The assistant reads no notes for someone without the permission
      Given Bob is looking at "Acme"
      When the assistant calls get_feed
      Then the assistant is not told "Off sick"

    Scenario: The change log of a note is hidden along with the note
      Given Bob can view change logs
      When Alice leaves the note "Back on Monday" on "Acme"
      And Bob looks at the list of change logs
      Then the list is about nothing

    Scenario: The time tracked on the record is left out of the list of work logs
      Given Alice can view and add work logs
      And Bob can view work logs
      And Alice is tracking time on "Acme"
      When Bob looks at the list of work logs
      Then the list is about nothing
      When Alice looks at the list of work logs
      Then the list is about "Acme"

    Scenario: Someone without the permission may not track time on the record
      Given Bob can view and add work logs
      When Bob starts tracking time on "Acme"
      Then it is forbidden
      And Bob is not tracking time

    Scenario: Superusers read every note
      Given Dave is a superuser
      When Dave looks at the activity of "Acme"
      Then the notes shown are "Off sick"

  Rule: Activity only some people may add to is read-only for the rest

    Background:
      Given only some people may add to the activity of customers
      And the group "HR" may add to the activity of customers

    Scenario: Everyone who may see the record reads its notes
      When Bob looks at the activity of "Acme"
      Then the notes shown are "Off sick"

    Scenario: A person whose group has the permission adds a note
      When Alice leaves the note "Back on Monday" on "Acme"
      Then it succeeds
      And the activity of "Acme" is "Back on Monday" and "Off sick"

    Scenario: Someone without the permission may not add a note
      When Bob leaves the note "Get well soon" on "Acme"
      Then it is forbidden
      And the activity of "Acme" is "Off sick"

    Scenario: Someone without the permission may not log a call on the record either
      When Bob logs the call "Checked in" on "Acme"
      Then it is forbidden
      And no call "Checked in" was made

    Scenario: A person whose group has the permission tracks time on the record
      Given Alice can view and add work logs
      When Alice starts tracking time on "Acme"
      Then it succeeds
      And Alice is tracking time on "Acme"

    Scenario: Someone without the permission sees the time tracked on the record, but may not track any
      Given Bob can view and add work logs
      And Alice is tracking time on "Acme"
      When Bob looks at the list of work logs
      Then the list is about "Acme"
      When Bob starts tracking time on "Acme"
      Then it is forbidden
      And Bob is not tracking time

    Scenario: Someone without the permission may not change a note already there
      When Bob changes the body of "Off sick" to "Edited"
      Then it is not found

    Scenario: An MCP client may not add a note for someone without the permission
      Given the server lets MCP clients write directly
      And Bob connected the MCP client "Research Bot" with write access
      When an MCP client acting for Bob adds the note "Get well soon" to "Acme"
      Then the client is refused with "Permission denied"
      And the activity of "Acme" is "Off sick"

    Scenario: The assistant may not propose a note for someone without the permission
      Given Bob is looking at "Acme"
      When the assistant calls propose_create_note with:
        | body | Get well soon |
      Then the assistant is refused with "You may not add to the activity of customers"
      And the assistant has proposed nothing

    Scenario: Notes on other types of records are added as before
      Given Bob can view tickets
      When Bob leaves the note "Fixed" on "Broken printer"
      Then it succeeds

  Rule: The permissions come from the project's declaration

    Scenario: The database gets a permission for each restricted activity
      Given only some people may see the activity of customers
      When the database is set up
      Then the permission "Can add to the activity of customer" exists
      And the permission "Can view the activity of customer" exists

    Scenario: An activity restricted at an unknown level is reported before the project starts
      Given customers guard their activity at the level "secret"
      When the record types are checked
      Then the record type check fails with "crudkit.E007" saying "restricted_feed is 'secret'"
