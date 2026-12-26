import { openPool } from "./database.js";
import { processNext } from "./queue.js";

const pool = openPool();
try {
  const job = await processNext(pool);
  console.log(JSON.stringify(job ?? { state: "idle" }));
} finally {
  await pool.end();
}
