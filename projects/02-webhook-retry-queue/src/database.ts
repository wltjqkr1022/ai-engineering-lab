import { Pool } from "pg";

export function openPool() {
  const connectionString = process.env.DATABASE_URL;
  if (!connectionString) throw new Error("Set DATABASE_URL to the local PostgreSQL database.");

  const pool = new Pool({ connectionString, connectionTimeoutMillis: 5000 });
  pool.on("error", (error) => console.error("Idle PostgreSQL connection failed", error.message));
  return pool;
}
