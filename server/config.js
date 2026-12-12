import 'dotenv/config';
import crypto from 'node:crypto';
import path from 'node:path';

// Ephemeral fallback secret so dev works out of the box if JWT_SECRET is empty.
const ephemeralJwtSecret = crypto.randomBytes(32).toString('hex');

export function loadConfig(overrides = {}) {
  const port = Number(overrides.port ?? process.env.PORT ?? 3000);
  const dryRunEnv = overrides.dryRun ?? process.env.DRY_RUN;
  const dryRun = dryRunEnv === undefined ? true : String(dryRunEnv).toLowerCase() !== 'false';
  const dbPath = overrides.dbPath ?? process.env.DB_PATH ?? path.resolve(process.cwd(), 'data', 'proctor.db');
  const jwtSecret = overrides.jwtSecret || process.env.JWT_SECRET || ephemeralJwtSecret;

  return {
    port,
    dryRun,
    dbPath,
    jwtSecret,
    geminiModel: process.env.GEMINI_MODEL || 'gemini-3.8-flash',
    whatsappToken: overrides.whatsappToken ?? process.env.WHATSAPP_TOKEN ?? '',
    whatsappPhoneNumberId: overrides.whatsappPhoneNumberId ?? process.env.WHATSAPP_PHONE_NUMBER_ID ?? '',
    whatsappVerifyToken: overrides.whatsappVerifyToken ?? process.env.WHATSAPP_VERIFY_TOKEN ?? '',
    whatsappAppSecret: overrides.whatsappAppSecret ?? process.env.WHATSAPP_APP_SECRET ?? '',
    whatsappApiVersion: overrides.whatsappApiVersion ?? process.env.WHATSAPP_API_VERSION ?? 'v21.0',
  };
}
