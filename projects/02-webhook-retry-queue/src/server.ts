import { openPool } from "./database.js";
import { enqueue } from "./queue.js";
import { buildApp } from "./webhook.js";

const pool = openPool();
const app = buildApp((event) => enqueue(pool, event));
app.addHook("onClose", () => pool.end());

const url = await app.listen({ host: "127.0.0.1", port: Number(process.env.PORT ?? 3000) });
console.log(`Listening on ${url}`);

process.once("SIGINT", () => app.close());
process.once("SIGTERM", () => app.close());
