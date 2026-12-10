import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import pg from "pg";
import { DEFAULT_TEMPLATES } from "../src/server/modules/access/domain/permissions.ts";

const url = new URL(process.env.WEB_MIGRATION_DATABASE_URL);
if (!url.pathname.startsWith("/compass_web_test_")) throw new Error("需要独立的 Web 测试库");
const { tenant, workspace, users } = JSON.parse(readFileSync(0, "utf8"));
if (
  users.length !== 24 ||
  new Set(users.map((u) => u.id)).size !== 24 ||
  users.some((u) => !/^eval_user_a_(baseline|treatment)_c(0[1-9]|10)[ab]?$/.test(u.name))
)
  throw new Error("评测需要两组各 12 个独立身份");
const db = new pg.Client({ connectionString: url.href });
await db.connect();
try {
  await db.query("BEGIN");
  const fixture = await db.query(
    "SELECT password_hash FROM web.app_user WHERE login_name='teaching.analyst'",
  );
  if (fixture.rows.length !== 1) throw new Error("请先初始化教学身份");
  for (const { name, id } of users) {
    await db.query(
      "INSERT INTO web.app_user(id,login_name,password_hash,display_name) VALUES ($1,$2,$3,'经营分析评测') ON CONFLICT DO NOTHING",
      [id, name, fixture.rows[0].password_hash],
    );
    const account = await db.query("SELECT id FROM web.app_user WHERE login_name=$1", [name]);
    if (account.rows[0]?.id !== id) throw new Error("测试身份 ID 冲突");
    await db.query(
      "INSERT INTO web.tenant_member(id,tenant_id,user_id,role_key) VALUES ($1,$2,$3,'member') ON CONFLICT DO NOTHING",
      [randomUUID(), tenant, id],
    );
    await db.query(
      `INSERT INTO web.workspace_member
        (id,tenant_id,workspace_id,tenant_member_id,role_key,permission_keys)
       SELECT $1,$2,$3,id,'analyst',$4 FROM web.tenant_member WHERE tenant_id=$2 AND user_id=$5
       ON CONFLICT (tenant_id,workspace_id,tenant_member_id) DO UPDATE SET permission_keys=EXCLUDED.permission_keys`,
      [
        randomUUID(),
        tenant,
        workspace,
        [...DEFAULT_TEMPLATES.analyst, "models.invoke", "semantics.read", "semantics.query"],
        id,
      ],
    );
  }
  await db.query("COMMIT");
} finally {
  await db.end();
}
