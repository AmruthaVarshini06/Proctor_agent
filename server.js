import fs from 'node:fs';
import path from 'node:path';
import express from 'express';
import { loadConfig } from './server/config.js';
import { initDatabase, seedDemoData } from './server/db.js';
import { createApp } from './server/app.js';

async function startServer() {
  const config = loadConfig();
  const db = initDatabase(config.dbPath);
  seedDemoData(db);

  const app = createApp({ db, config });

  if (process.env.NODE_ENV === 'production') {
    const distDir = path.resolve(process.cwd(), 'dist');
    app.use(express.static(distDir));
    app.get('*', (_req, res) => {
      res.sendFile(path.join(distDir, 'index.html'));
    });
  } else {
    const { createServer: createViteServer } = await import('vite');
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: 'spa',
    });
    app.use(vite.middlewares);

    app.use('*', async (req, res, next) => {
      if (req.originalUrl.startsWith('/api') || req.originalUrl.startsWith('/webhook')) {
        return next();
      }
      try {
        const indexPath = path.resolve(process.cwd(), 'index.html');
        const template = fs.readFileSync(indexPath, 'utf-8');
        const html = await vite.transformIndexHtml(req.originalUrl, template);
        res.status(200).set({ 'Content-Type': 'text/html' }).end(html);
      } catch (err) {
        next(err);
      }
    });
  }

  app.listen(config.port, '0.0.0.0', () => {
    console.log(`Proctor Agent listening on http://localhost:${config.port} (DRY_RUN=${config.dryRun})`);
  });
}

startServer();
