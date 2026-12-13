import express from 'express';
import {
  createAuthRateLimiter,
  createGeminiRateLimiter,
  createRequireAuth,
  createWebhookRateLimiter,
} from './middleware/auth.js';
import { isWhatsAppConfigured } from './lib/whatsapp.js';
import { createAuthRouter } from './routes/auth.js';
import { createProctorRouter } from './routes/proctor.js';
import { createImportRouter } from './routes/import.js';
import { createAgentRouter } from './routes/agent.js';
import { createMessagesRouter } from './routes/messages.js';
import { createPollsRouter } from './routes/polls.js';
import { createWebhookRouter } from './routes/webhook.js';

export function createApp({
  db,
  config,
  geminiOptions = {},
  agentOptions = {},
  whatsappOptions = {},
}) {
  const app = express();
  app.set('trust proxy', 1);
  app.use(
    express.json({
      limit: '1mb',
      verify: (req, _res, buf) => {
        req.rawBody = buf;
      },
    })
  );

  const requireAuth = createRequireAuth(db, config.jwtSecret);
  const authLimiter = createAuthRateLimiter();
  const geminiLimiter = createGeminiRateLimiter();
  const webhookLimiter = createWebhookRateLimiter();

  app.get('/api/health', (_req, res) => {
    res.json({
      ok: true,
      dryRun: config.dryRun,
      whatsappProvider: config.whatsappProvider || 'meta',
      whatsappConfigured: isWhatsAppConfigured(config),
    });
  });

  app.use('/api/auth', createAuthRouter({ db, config, requireAuth, authLimiter }));
  app.use('/api/proctor', createProctorRouter({ db, requireAuth }));
  app.use('/api/import', createImportRouter({ db, config, requireAuth, geminiLimiter, geminiOptions }));
  app.use('/api', createAgentRouter({ db, config, requireAuth, geminiLimiter, agentOptions }));
  app.use('/api/messages', createMessagesRouter({ db, config, requireAuth, whatsappOptions }));
  app.use('/api/polls', createPollsRouter({ db, config, requireAuth, whatsappOptions }));
  app.use('/webhook', createWebhookRouter({ db, config, webhookLimiter }));

  return app;
}
