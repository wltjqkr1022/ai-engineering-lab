import { afterAll, beforeEach, expect, it, vi } from "vitest";
import { buildApp, type Webhook } from "../src/webhook.js";

const enqueue = vi.fn<(event: Webhook) => Promise<boolean>>();
const app = buildApp(enqueue);
const reading: Webhook = {
  eventId: "reading-1",
  type: "garden.reading",
  payload: { potId: "blue", moisturePercent: 23 },
};

beforeEach(() => {
  enqueue.mockReset();
});

afterAll(() => app.close());

it.each([
  ["missing event ID", { type: reading.type, payload: reading.payload }],
  ["blank event ID", { ...reading, eventId: " " }],
  ["oversize event ID", { ...reading, eventId: "a".repeat(65) }],
  ["incorrect event type", { ...reading, type: "garden.unknown" }],
  ["missing pot ID", { ...reading, payload: { moisturePercent: 12 } }],
  ["string percentage", { ...reading, payload: { potId: "blue", moisturePercent: "23" } }],
  ["out of range", { ...reading, payload: { potId: "blue", moisturePercent: 101 } }],
  ["unknown simulation", { ...reading, payload: { ...reading.payload, simulation: "typo" } }],
  ["extra property", { ...reading, debug: true }],
  ["extra payload property", { ...reading, payload: { ...reading.payload, debug: true } }],
  ["invalid JSON", '{"eventId":'],
] as const)("rejects %s before enqueue", async (_reason, payload) => {
  const response = await app.inject({
    method: "POST",
    url: "/webhooks",
    headers: { "content-type": "application/json" },
    payload,
  });
  expect(response.statusCode).toBe(400);
  expect(enqueue).not.toHaveBeenCalled();
});

it("passes the validated envelope through and distinguishes a duplicate", async () => {
  enqueue.mockResolvedValueOnce(true).mockResolvedValueOnce(false);
  const send = () => app.inject({ method: "POST", url: "/webhooks", payload: reading });
  const accepted = await send();
  expect(enqueue).toHaveBeenCalledWith(reading);
  expect(accepted.statusCode).toBe(202);
  expect(accepted.json()).toEqual({ eventId: reading.eventId, status: "accepted" });
  const duplicate = await send();
  expect(duplicate.statusCode).toBe(200);
  expect(duplicate.json()).toEqual({ eventId: reading.eventId, status: "duplicate" });
});

it("does not acknowledge a failed write or expose database details", async () => {
  enqueue.mockRejectedValueOnce(new Error("private database error"));
  const response = await app.inject({ method: "POST", url: "/webhooks", payload: reading });
  expect(response.statusCode).toBe(503);
  expect(response.json()).toEqual({ error: "Queue unavailable" });
});
