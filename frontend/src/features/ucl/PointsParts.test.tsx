import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, test } from "vitest";
import { PartsRow, PointsButton } from "./PointsParts";

afterEach(cleanup);

const back = {
  playerId: 7, name: "Ann Back", xpts: 3.6,
  components: { appearance: 1.75, goals: 0.7, assists: 0.42, recoveries: 1, saves: 0, conceded: -0.73, cs_prob: 0.15 },
};

function Table({ p }: { p: Parameters<typeof PointsButton>[0]["p"] }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <table>
      <tbody>
        <tr>
          <td>
            <PointsButton p={p} open={open === p.playerId} onToggle={setOpen} />
          </td>
        </tr>
        {open === p.playerId && <PartsRow p={p} columns={1} />}
      </tbody>
    </table>
  );
}

test("a player's points open into their parts", () => {
  render(<Table p={back} />);
  const button = screen.getByRole("button", { name: /Ann Back: 3.6 points/ });
  expect(screen.getAllByRole("row")).toHaveLength(1);
  fireEvent.click(button);
  expect(button).toHaveAttribute("aria-expanded", "true");
  // the parts he has, and nothing else that comes with them
  expect(screen.getAllByRole("row")[1]).toHaveTextContent(/^playing \+1\.8\s*goals \+0\.7\s*assists \+0\.4\s*balls recovered \+1\.0\s*goals conceded −0\.7$/);
  fireEvent.click(button);
  expect(screen.getAllByRole("row")).toHaveLength(1);
});

test("without parts it's just the number", () => {
  render(<Table p={{ ...back, components: null }} />);
  expect(screen.queryByRole("button")).toBeNull();
  expect(screen.getByRole("cell")).toHaveTextContent("3.6");
});
