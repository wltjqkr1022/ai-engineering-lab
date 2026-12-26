import Fastify from "fastify";

export interface Webhook {
  eventId: string;
  type: "garden.reading";
  payload: {
    potId: string;
    moisturePercent: number;
    simulation?: "busy_once" | "busy_always";
  };
}

const identifier = {
  type: "string",
  maxLength: 64,
  pattern: "^[A-Za-z0-9][A-Za-z0-9_-]*$",
};

const body = {
  type: "object",
  additionalProperties: false,
  required: ["eventId", "type", "payload"],
  properties: {
    eventId: identifier,
    type: { const: "garden.reading" },
    payload: {
      type: "object",
      additionalProperties: false,
      required: ["potId", "moisturePercent"],
      properties: {
        potId: identifier,
        moisturePercent: { type: "integer", minimum: 0, maximum: 100 },
        simulation: { enum: ["busy_once", "busy_always"] },
      },
    },
  },
};

export function buildApp(enqueue: (event: Webhook) => Promise<boolean>) {
  const app = Fastify({
    ajv: { customOptions: { coerceTypes: false, removeAdditional: false } },
  });

  app.post<{ Body: Webhook }>("/webhooks", { schema: { body } }, async (request, reply) => {
    try {
      const inserted = await enqueue(request.body);
      return reply.code(inserted ? 202 : 200).send({
        eventId: request.body.eventId,
        status: inserted ? "accepted" : "duplicate",
      });
    } catch {
      return reply.code(503).send({ error: "Queue unavailable" });
    }
  });

  return app;
}
