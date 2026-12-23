import "global-jsdom/register";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { renderToStaticMarkup } from "react-dom/server";

import { ApiError } from "../../lib/api.ts";
import ResearchDesk, { EXAMPLE_PROMPTS } from "./ResearchDesk.tsx";

afterEach(cleanup);

const OFFLINE = "The research agent needs the backend running.";

function submitButton(): HTMLButtonElement {
  return screen.getByRole("button", { name: /Run research|Running/ }) as HTMLButtonElement;
}

test("a build without an API prerenders offline and stays offline after mount", (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => {
    throw new Error("unexpected API request");
  });
  const desk = <ResearchDesk checkHealth={null} />;
  const html = renderToStaticMarkup(desk);
  assert.ok(html.includes(OFFLINE));
  assert.match(html, /data-state="offline"/);
  assert.doesNotMatch(html, /Checking the research API/);

  render(desk);
  assert.equal(screen.getByTestId("source-chip").getAttribute("data-state"), "offline");
  assert.equal(submitButton().disabled, true);
  assert.equal(screen.queryByRole("button", { name: "Check again" }), null);
  assert.equal(fetch.mock.callCount(), 0);
});

test("offline backend shows the calm offline state before any submit", async () => {
  let submitted = false;
  render(
    <ResearchDesk
      checkHealth={async () => false}
      submit={async () => {
        submitted = true;
        return { research_id: "r1", status: "queued" };
      }}
    />
  );
  await screen.findByText(OFFLINE);
  assert.equal(submitButton().disabled, true);
  assert.equal(screen.queryByRole("alert"), null, "offline is a status, not an error");
  const lab = screen.getByRole("link", { name: /Explore the Eval Lab \(works offline\)/ });
  assert.equal(lab.getAttribute("href"), "/lab");
  assert.ok(screen.getByText("make api"));
  assert.equal(screen.getByTestId("source-chip").getAttribute("data-state"), "offline");
  fireEvent.change(screen.getByLabelText("Research question"), { target: { value: "anything" } });
  fireEvent.submit(submitButton().closest("form") as HTMLFormElement);
  assert.equal(submitted, false, "an offline form never submits");
});

test("submit stays disabled while the health check runs", async () => {
  let finish: (ok: boolean) => void = () => undefined;
  render(<ResearchDesk checkHealth={() => new Promise<boolean>((done) => (finish = done))} />);
  assert.equal(submitButton().disabled, true);
  assert.equal(screen.getByTestId("source-chip").getAttribute("data-state"), "checking");
  assert.equal(screen.queryByText(OFFLINE), null);
  await act(async () => finish(true));
  await waitFor(() => assert.equal(submitButton().disabled, false));
  assert.equal(screen.getByTestId("source-chip").getAttribute("data-state"), "live");
});

test("a rejected health check counts as offline, and Check again recovers", async () => {
  let healthy = false;
  render(
    <ResearchDesk
      checkHealth={async () => {
        if (!healthy) throw new Error("network down");
        return true;
      }}
    />
  );
  await screen.findByText(OFFLINE);
  healthy = true;
  fireEvent.click(screen.getByRole("button", { name: "Check again" }));
  await waitFor(() => assert.equal(screen.queryByText(OFFLINE), null));
  assert.equal(submitButton().disabled, false);
});

test("a real submit error is shown as an error callout", async () => {
  render(
    <ResearchDesk
      checkHealth={async () => true}
      submit={async () => {
        throw new ApiError("Research queue is unavailable", 503);
      }}
    />
  );
  await waitFor(() => assert.equal(submitButton().disabled, false));
  fireEvent.change(screen.getByLabelText("Research question"), { target: { value: "What changed at TSMC?" } });
  fireEvent.click(submitButton());
  const alert = await screen.findByRole("alert");
  assert.ok(alert.textContent?.includes("Research could not run"));
  assert.ok(alert.textContent?.includes("Research queue is unavailable"));
  assert.equal(screen.queryByText(OFFLINE), null);
});

test("an empty question is rejected without calling the API", async () => {
  let submitted = false;
  render(
    <ResearchDesk
      checkHealth={async () => true}
      submit={async () => {
        submitted = true;
        return { research_id: "r1", status: "queued" };
      }}
    />
  );
  await waitFor(() => assert.equal(submitButton().disabled, false));
  fireEvent.change(screen.getByLabelText("Research question"), { target: { value: "   " } });
  fireEvent.click(submitButton());
  const alert = await screen.findByRole("alert");
  assert.ok(alert.textContent?.includes("Enter a research question."));
  assert.equal(submitted, false);
});

test("example chips fill the command bar", async () => {
  render(<ResearchDesk checkHealth={async () => true} />);
  assert.equal(EXAMPLE_PROMPTS.length, 3);
  fireEvent.click(screen.getByRole("button", { name: EXAMPLE_PROMPTS[1] }));
  assert.equal((screen.getByLabelText("Research question") as HTMLInputElement).value, EXAMPLE_PROMPTS[1]);
});
