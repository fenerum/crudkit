import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import Permissions, { mayLabel, reasons } from "./Permissions";

const api = vi.hoisted(() => ({ permissions: vi.fn() }));

vi.mock("../data/api", () => {
  class Client {
    permissions = api.permissions;
  }
  return { default: Client };
});

vi.mock("../context/AuthContext", () => ({ useAuth: () => ({ user: { id: 2 } }) }));

const metadata = { fields: { email: { verbose_name: "email" } } };

function person(overrides: Record<string, unknown>) {
  return {
    id: 1,
    label: "Alice",
    view: true,
    change: false,
    delete: false,
    superuser: false,
    groups: [],
    direct: false,
    owner: false,
    fields: {},
    activity: null,
    ...overrides,
  };
}

function renderPermissions() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <Permissions type="CUS" id="CUS1" metadata={metadata} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.permissions.mockReset();
});

describe("Permissions", () => {

  test("lists each person, what they may do and why", async () => {
    api.permissions.mockResolvedValue({
      people: [
        person({ id: 1, label: "Alice", change: true, delete: true, superuser: true, fields: { email: "edit" } }),
        person({ id: 2, label: "Bob", change: true, direct: true, fields: { email: "view" } }),
        person({ id: 3, label: "Dave", groups: ["Sales"], fields: { email: null } }),
      ],
      restricted_fields: ["email"],
      restricted_activity: false,
    });
    renderPermissions();

    expect(await screen.findByText("3 people can see this record.")).toBeInTheDocument();
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("View, change and delete")).toBeInTheDocument();
    expect(within(rows[0]).getByText("Superuser")).toBeInTheDocument();
    expect(within(rows[0]).getByText("Can change")).toBeInTheDocument();
    expect(within(rows[1]).getByText("(you)")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Own permission")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Can see")).toBeInTheDocument();
    expect(within(rows[2]).getByText("Sales")).toBeInTheDocument();
    expect(within(rows[2]).getByText("Hidden")).toBeInTheDocument();
    expect(screen.queryByText("Activity")).not.toBeInTheDocument();
  });

  test("says when only editors may see who has access", async () => {
    api.permissions.mockRejectedValue(Object.assign(new Error("Forbidden"), { statusCode: 403 }));
    renderPermissions();
    expect(await screen.findByText(/Only people who may change this record/)).toBeInTheDocument();
    expect(api.permissions).toHaveBeenCalledTimes(1);
  });

  test("labels", () => {
    expect(mayLabel(person({}))).toBe("View");
    expect(mayLabel(person({ change: true }))).toBe("View and change");
    expect(reasons(person({ owner: true, groups: ["A", "B"] }))).toEqual(["A", "B", "Created it"]);
  });
});
