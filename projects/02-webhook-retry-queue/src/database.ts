import { Pool } from "pg";

export function openPool(onIdleError = () => console.error("Idle PostgreSQL connection failed")) {
  const connectionString = process.env.DATABASE_URL;
  if (!connectionString) throw new Error("Set DATABASE_URL to the local PostgreSQL database.");

  const pool = new Pool({ connectionString, connectionTimeoutMillis: 5000 });
  // pg supplies the raw error and client. Neither belongs in the diagnostic.
  pool.on("error", () => onIdleError());
  return pool;
}
