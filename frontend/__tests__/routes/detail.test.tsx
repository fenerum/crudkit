import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, test, vi } from "vitest";
import { TopbarSlotsProvider, useTopbarSlotsValue } from "../../components/ui";
import Detail from "../../src/routes/detail";

const api = vi.hoisted(() => ({ metadata: {} as Record<string, unknown> }));

vi.mock("../../data/api", () => {
  class Client {
    async retrieve() { return { id: "AUT1", label: "Octavia E. Butler" }; }
    async list() { return []; }
    async metadata() { return api.metadata; }
  }
  return { default: Client };
});
vi.mock("../../data/artifacts", () => ({ useArtifacts: () => ({ data: [] }) }));
vi.mock("../../data/jobs", () => ({ useJobsFor: () => [] }));
vi.mock("../../components/JobTray", () => ({ jobProgressText: () => "" }));
vi.mock("../../components/Artifacts/ArtifactTool", () => ({ default: () => null }));
vi.mock("../../components/DetailPane", () => ({ default: () => null }));
vi.mock("../../components/Feed", () => ({ default: () => null }));
vi.mock("../../components/History", () => ({ default: () => null }));

function Topbar() {
  const { right, primary } = useTopbarSlotsValue() as any;
  return <>{right}{primary}</>;
}

async function openRecord(permissions: Record<string, boolean>) {
  api.metadata = { type: "AUT", verbose_name: "author", fields: {}, relations: [], actions: [], ...permissions };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/AUT1"]}>
        <TopbarSlotsProvider>
          <Topbar />
          <Routes>
            <Route path="/:segment" element={<Detail />} />
            <Route path="/:segment/edit" element={<>The edit form</>} />
          </Routes>
        </TopbarSlotsProvider>
      </MemoryRouter>
    </QueryClientProvider>
  );
  fireEvent.click(await screen.findByRole("button", { name: /^Actions/ }));
  expect(screen.getByRole("menuitem", { name: /^History/ })).toBeInTheDocument();
}

const pressE = () => fireEvent.keyDown(document, { key: "e", code: "KeyE" });

describe("a record's page", () => {
  test("offers to edit and delete the record to those who may", async () => {
    await openRecord({ can_change: true, can_delete: true });
    expect(screen.getByRole("link", { name: /^Edit/ })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /^Delete/ })).toBeInTheDocument();
    pressE();
    expect(await screen.findByText("The edit form")).toBeInTheDocument();
  });

  test("does not offer them to those who may not", async () => {
    await openRecord({ can_change: false, can_delete: false });
    expect(screen.queryByRole("link", { name: /^Edit/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: /^Delete/ })).not.toBeInTheDocument();
    pressE();
    expect(screen.queryByText("The edit form")).not.toBeInTheDocument();
  });
});
