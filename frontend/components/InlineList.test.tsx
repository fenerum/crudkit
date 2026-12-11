import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, test, vi } from "vitest";
import InlineList from "./InlineList";

vi.mock("../data/api", () => {
  class Client {
    async list() {
      return [{ id: "BOK1", title: "Kindred", price: "12.50" }];
    }
  }
  return { default: Client };
});

const title = { name: "title", verbose_name: "Name", type: "CharField" };
const price = { name: "price", verbose_name: "Price", type: "CharField" };

async function renderBooks(metadata: Record<string, unknown>) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <InlineList
          fields={["title", "price"]}
          model="BOK"
          metadata={{ verbose_name_plural: "books", can_delete: true, ...metadata }}
          parent_object_id="AUT1"
          related_field_name="author"
        />
      </MemoryRouter>
    </QueryClientProvider>
  );
  expect(await screen.findByText("Kindred")).toBeInTheDocument();
}

describe("InlineList", () => {
  test("shows the columns it is given", async () => {
    await renderBooks({ fields: { title, price } });
    expect(screen.getByText("Name")).toBeInTheDocument();
    expect(screen.getByText("Price")).toBeInTheDocument();
    expect(screen.getByText("12.50")).toBeInTheDocument();
  });

  test("leaves out a column the person may not see", async () => {
    await renderBooks({ fields: { title } });
    expect(screen.getByText("Name")).toBeInTheDocument();
    expect(screen.queryByText("price")).not.toBeInTheDocument();
    expect(screen.queryByText("[undefined]")).not.toBeInTheDocument();
  });

  test("offers to delete a row to those who may", async () => {
    await renderBooks({ fields: { title } });
    expect(screen.getByRole("link", { name: "Delete" })).toBeInTheDocument();
  });

  test("does not offer to delete a row to those who may not", async () => {
    await renderBooks({ fields: { title }, can_delete: false });
    expect(screen.queryByRole("link", { name: "Delete" })).not.toBeInTheDocument();
  });
});
