import crypto from 'node:crypto';

export function formatWhatsAppRecipient(phone) {
  return String(phone || '').replace(/[^\d]/g, '');
}

export function normalizeWebhookPhone(waIdOrFrom) {
  const digits = String(waIdOrFrom || '').replace(/[^\d]/g, '');
  if (!digits) return '';
  return `+${digits}`;
}

export function verifyWebhookSignature({ rawBody, signatureHeader, appSecret }) {
  if (!appSecret || !rawBody || typeof signatureHeader !== 'string') {
    return false;
  }

  const trimmed = signatureHeader.trim();
  if (!trimmed.startsWith('sha256=')) {
    return false;
  }

  const providedHex = trimmed.slice('sha256='.length).toLowerCase();
  if (!/^[0-9a-f]{64}$/.test(providedHex)) {
    return false;
  }

  const expectedHex = crypto
    .createHmac('sha256', appSecret)
    .update(rawBody)
    .digest('hex');

  const providedBuf = Buffer.from(providedHex, 'hex');
  const expectedBuf = Buffer.from(expectedHex, 'hex');
  if (providedBuf.length !== expectedBuf.length) {
    return false;
  }

  return crypto.timingSafeEqual(providedBuf, expectedBuf);
}

export function verifyWebhookTokenMatch(providedToken, expectedToken) {
  if (!expectedToken || typeof providedToken !== 'string') {
    return false;
  }
  const a = Buffer.from(providedToken, 'utf8');
  const b = Buffer.from(expectedToken, 'utf8');
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

export function classifyWhatsAppError(metaError) {
  const code = Number(metaError?.code || 0);
  const rawMessage = String(
    metaError?.error_data?.details || metaError?.message || 'WhatsApp delivery failed.'
  );
  const lower = rawMessage.toLowerCase();

  const isWindowError =
    code === 131047 ||
    code === 131026 ||
    lower.includes('24 hour') ||
    lower.includes('24-hour') ||
    lower.includes('re-engagement') ||
    lower.includes('outside the allowed window');

  if (isWindowError) {
    return {
      windowError: true,
      errorCode: code || 131047,
      errorMessage:
        '24-hour WhatsApp messaging window expired for this parent. Ask the parent to send a message first, or use an approved Meta template.',
    };
  }

  return {
    windowError: false,
    errorCode: code || 0,
    errorMessage: rawMessage.slice(0, 240),
  };
}

export async function sendWhatsAppTextMessage({
  token,
  phoneNumberId,
  apiVersion = 'v21.0',
  to,
  body,
  timeoutMs = 10000,
  fetchFn = fetch,
}) {
  if (!token || !phoneNumberId) {
    return {
      ok: false,
      windowError: false,
      errorCode: 0,
      errorMessage: 'WhatsApp credentials (WHATSAPP_TOKEN / WHATSAPP_PHONE_NUMBER_ID) are not configured.',
    };
  }

  const recipientDigits = formatWhatsAppRecipient(to);
  if (!recipientDigits) {
    return {
      ok: false,
      windowError: false,
      errorCode: 0,
      errorMessage: 'Invalid recipient phone number.',
    };
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const url = `https://graph.facebook.com/${apiVersion}/${encodeURIComponent(phoneNumberId)}/messages`;
    const response = await fetchFn(url, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        messaging_product: 'whatsapp',
        recipient_type: 'individual',
        to: recipientDigits,
        type: 'text',
        text: {
          preview_url: false,
          body: String(body || ''),
        },
      }),
      signal: controller.signal,
    });

    let data = {};
    try {
      data = await response.json();
    } catch {
      data = {};
    }

    if (response.ok && data?.messages?.[0]?.id) {
      return {
        ok: true,
        messageId: String(data.messages[0].id),
      };
    }

    const classified = classifyWhatsAppError(data?.error);
    return {
      ok: false,
      ...classified,
    };
  } catch (err) {
    const isTimeout = err?.name === 'AbortError';
    return {
      ok: false,
      windowError: false,
      errorCode: 0,
      errorMessage: isTimeout
        ? 'WhatsApp API request timed out.'
        : 'Network error while contacting WhatsApp Cloud API.',
    };
  } finally {
    clearTimeout(timer);
  }
}

export function buildWhatsAppInteractivePollPayload({
  to,
  pollRecipientId,
  bodyText,
  options,
}) {
  const recipientDigits = formatWhatsAppRecipient(to);
  const safeBody = String(bodyText || '').trim().slice(0, 1024);
  const safeOptions = Array.isArray(options) ? options.slice(0, 10) : [];

  if (safeOptions.length <= 3) {
    return {
      messaging_product: 'whatsapp',
      recipient_type: 'individual',
      to: recipientDigits,
      type: 'interactive',
      interactive: {
        type: 'button',
        body: { text: safeBody },
        action: {
          buttons: safeOptions.map((opt, idx) => ({
            type: 'reply',
            reply: {
              id: `poll:${pollRecipientId}:${idx}`,
              title: String(opt).slice(0, 20),
            },
          })),
        },
      },
    };
  }

  return {
    messaging_product: 'whatsapp',
    recipient_type: 'individual',
    to: recipientDigits,
    type: 'interactive',
    interactive: {
      type: 'list',
      body: { text: safeBody },
      action: {
        button: 'Choose option',
        sections: [
          {
            title: 'Options',
            rows: safeOptions.map((opt, idx) => ({
              id: `poll:${pollRecipientId}:${idx}`,
              title: String(opt).slice(0, 20),
            })),
          },
        ],
      },
    },
  };
}

export async function sendWhatsAppInteractivePoll({
  token,
  phoneNumberId,
  apiVersion = 'v21.0',
  to,
  pollRecipientId,
  bodyText,
  options,
  timeoutMs = 10000,
  fetchFn = fetch,
}) {
  if (!token || !phoneNumberId) {
    return {
      ok: false,
      windowError: false,
      errorCode: 0,
      errorMessage: 'WhatsApp credentials (WHATSAPP_TOKEN / WHATSAPP_PHONE_NUMBER_ID) are not configured.',
    };
  }

  const payload = buildWhatsAppInteractivePollPayload({
    to,
    pollRecipientId,
    bodyText,
    options,
  });

  if (!payload.to) {
    return {
      ok: false,
      windowError: false,
      errorCode: 0,
      errorMessage: 'Invalid recipient phone number.',
    };
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const url = `https://graph.facebook.com/${apiVersion}/${encodeURIComponent(phoneNumberId)}/messages`;
    const response = await fetchFn(url, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });

    let data = {};
    try {
      data = await response.json();
    } catch {
      data = {};
    }

    if (response.ok && data?.messages?.[0]?.id) {
      return {
        ok: true,
        messageId: String(data.messages[0].id),
      };
    }

    const classified = classifyWhatsAppError(data?.error);
    return {
      ok: false,
      ...classified,
    };
  } catch (err) {
    const isTimeout = err?.name === 'AbortError';
    return {
      ok: false,
      windowError: false,
      errorCode: 0,
      errorMessage: isTimeout
        ? 'WhatsApp API request timed out.'
        : 'Network error while contacting WhatsApp Cloud API.',
    };
  } finally {
    clearTimeout(timer);
  }
}
