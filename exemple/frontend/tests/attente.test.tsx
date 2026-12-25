import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { Attente, DELAI_DU_GRIOT } from "@/components/attente";

/** Fois où le griot a été téléchargé. */
const essai = vi.hoisted(() => ({ telecharge: 0 }));
vi.mock("@/components/kora/GriotChargeur", () => {
  essai.telecharge++;
  return { GriotChargeur: () => <span role="status">Le griot joue</span> };
});

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("annonce l'attente tout de suite, et ne télécharge le griot que si elle dure", async () => {
  render(<Attente />);
  await act(() => vi.advanceTimersByTimeAsync(DELAI_DU_GRIOT - 1));
  expect(screen.getByRole("status").textContent).toBe("Chargement…");
  expect(essai.telecharge).toBe(0);

  await act(() => vi.advanceTimersByTimeAsync(1));
  vi.useRealTimers();
  expect(await screen.findByText("Le griot joue")).toBeDefined();
  expect(screen.getAllByRole("status")).toHaveLength(1);
});
