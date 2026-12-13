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

export function isWhatsAppConfigured(config) {
  if (!config) return false;
  if (config.whatsappProvider === 'twilio') {
    return Boolean(
      config.twilioAccountSid && config.twilioAuthToken && config.twilioWhatsappFrom
    );
  }
  if (config.whatsappProvider === 'android_sms') {
    return Boolean(config.androidSmsGatewayUrl);
  }
  return Boolean(config.whatsappToken && config.whatsappPhoneNumberId);
}

export function getMissingWhatsAppCredentialsError(config) {
  if (config?.whatsappProvider === 'twilio') {
    return 'Live WhatsApp sending requires TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, and TWILIO_WHATSAPP_FROM in .env.';
  }
  if (config?.whatsappProvider === 'android_sms') {
    return 'Live SMS sending requires ANDROID_SMS_GATEWAY_URL in .env.';
  }
  return 'Live WhatsApp sending requires WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID in .env.';
}

export function formatTwilioWhatsAppAddress(phone) {
  const trimmed = String(phone || '').trim();
  if (!trimmed) return '';
  const withoutPrefix = trimmed.replace(/^whatsapp:/i, '').trim();
  const digits = withoutPrefix.replace(/[^\d]/g, '');
  if (!digits) return '';
  return `whatsapp:+${digits}`;
}

export function formatTwilioPollBody({ bodyText, options }) {
  const safeBody = String(bodyText || '').trim();
  const safeOptions = Array.isArray(options) ? options.slice(0, 10) : [];
  const optionLines = safeOptions.map((opt, idx) => `${idx + 1}. ${String(opt).trim()}`);
  return `${safeBody}\n\nReply with an option number:\n${optionLines.join('\n')}`;
}

export async function sendTwilioWhatsAppMessage({
  accountSid,
  authToken,
  from,
  to,
  body,
  timeoutMs = 10000,
  fetchFn = fetch,
}) {
  if (!accountSid || !authToken || !from) {
    return {
      ok: false,
      windowError: false,
      errorCode: 0,
      errorMessage:
        'Twilio credentials (TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_WHATSAPP_FROM) are not configured.',
    };
  }

  const fromAddr = formatTwilioWhatsAppAddress(from);
  const toAddr = formatTwilioWhatsAppAddress(to);
  if (!fromAddr || !toAddr) {
    return {
      ok: false,
      windowError: false,
      errorCode: 0,
      errorMessage: 'Invalid sender or recipient WhatsApp phone number.',
    };
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const url = `https://api.twilio.com/2010-04-01/Accounts/${encodeURIComponent(accountSid)}/Messages.json`;
    const authHeader = Buffer.from(`${accountSid}:${authToken}`, 'utf8').toString('base64');
    const formBody = new URLSearchParams({
      From: fromAddr,
      To: toAddr,
      Body: String(body || ''),
    });

    const response = await fetchFn(url, {
      method: 'POST',
      headers: {
        Authorization: `Basic ${authHeader}`,
        'Content-Type': 'application/x-www-form-urlencoded',
      },
      body: formBody.toString(),
      signal: controller.signal,
    });

    let data = {};
    try {
      data = await response.json();
    } catch {
      data = {};
    }

    if (response.ok && data?.sid) {
      return {
        ok: true,
        messageId: String(data.sid),
      };
    }

    const code = Number(data?.code || 0);
    const rawMsg = String(data?.message || 'Twilio WhatsApp delivery failed.');
    const isWindowError = code === 63016 || rawMsg.toLowerCase().includes('freeform');

    return {
      ok: false,
      windowError: isWindowError,
      errorCode: code,
      errorMessage: isWindowError
        ? 'Twilio 24-hour sandbox window expired for this recipient. Ask them to re-send "join <code-word>" to your Twilio Sandbox number.'
        : rawMsg.slice(0, 240),
    };
  } catch (err) {
    const isTimeout = err?.name === 'AbortError';
    return {
      ok: false,
      windowError: false,
      errorCode: 0,
      errorMessage: isTimeout
        ? 'Twilio API request timed out.'
        : 'Network error while contacting Twilio API.',
    };
  } finally {
    clearTimeout(timer);
  }
}

export async function sendAndroidSmsGatewayMessage({
  gatewayUrl,
  token = '',
  to,
  body,
  timeoutMs = 10000,
  fetchFn = fetch,
}) {
  const cleanUrl = String(gatewayUrl || '').trim();
  if (!cleanUrl) {
    return {
      ok: false,
      windowError: false,
      errorCode: 0,
      errorMessage: 'ANDROID_SMS_GATEWAY_URL is not configured.',
    };
  }

  const digits = formatWhatsAppRecipient(to);
  if (!digits) {
    return {
      ok: false,
      windowError: false,
      errorCode: 0,
      errorMessage: 'Invalid recipient phone number.',
    };
  }
  const normalizedPhone = `+${digits}`;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const headers = {
      'Content-Type': 'application/json',
    };
    if (token) {
      headers.Authorization = String(token).trim();
    }

    const response = await fetchFn(cleanUrl, {
      method: 'POST',
      headers,
      body: JSON.stringify({
        to: normalizedPhone,
        message: String(body || ''),
      }),
      signal: controller.signal,
    });

    if (response.ok) {
      return {
        ok: true,
        messageId: `sms_${Date.now()}_${digits.slice(-4)}`,
      };
    }

    const errText = await response.text().catch(() => '');
    return {
      ok: false,
      windowError: false,
      errorCode: response.status,
      errorMessage: (errText || `Android SMS Gateway returned HTTP ${response.status}.`).slice(0, 240),
    };
  } catch (err) {
    const isTimeout = err?.name === 'AbortError';
    return {
      ok: false,
      windowError: false,
      errorCode: 0,
      errorMessage: isTimeout
        ? 'Android SMS Gateway request timed out.'
        : 'Could not reach Android SMS Gateway. Ensure your phone and PC are on the same Wi-Fi and the app is running.',
    };
  } finally {
    clearTimeout(timer);
  }
}

export async function sendConfiguredWhatsAppText({ config, to, body, fetchFn = fetch }) {
  if (config?.whatsappProvider === 'twilio') {
    return sendTwilioWhatsAppMessage({
      accountSid: config.twilioAccountSid,
      authToken: config.twilioAuthToken,
      from: config.twilioWhatsappFrom,
      to,
      body,
      fetchFn,
    });
  }

  if (config?.whatsappProvider === 'android_sms') {
    return sendAndroidSmsGatewayMessage({
      gatewayUrl: config.androidSmsGatewayUrl,
      token: config.androidSmsGatewayToken,
      to,
      body,
      fetchFn,
    });
  }

  return sendWhatsAppTextMessage({
    token: config?.whatsappToken,
    phoneNumberId: config?.whatsappPhoneNumberId,
    apiVersion: config?.whatsappApiVersion,
    to,
    body,
    fetchFn,
  });
}

export async function sendConfiguredWhatsAppPoll({
  config,
  to,
  pollRecipientId,
  bodyText,
  options,
  fetchFn = fetch,
}) {
  if (config?.whatsappProvider === 'twilio') {
    const formattedBody = formatTwilioPollBody({ bodyText, options });
    return sendTwilioWhatsAppMessage({
      accountSid: config.twilioAccountSid,
      authToken: config.twilioAuthToken,
      from: config.twilioWhatsappFrom,
      to,
      body: formattedBody,
      fetchFn,
    });
  }

  if (config?.whatsappProvider === 'android_sms') {
    const formattedBody = formatTwilioPollBody({ bodyText, options });
    return sendAndroidSmsGatewayMessage({
      gatewayUrl: config.androidSmsGatewayUrl,
      token: config.androidSmsGatewayToken,
      to,
      body: formattedBody,
      fetchFn,
    });
  }

  return sendWhatsAppInteractivePoll({
    token: config?.whatsappToken,
    phoneNumberId: config?.whatsappPhoneNumberId,
    apiVersion: config?.whatsappApiVersion,
    to,
    pollRecipientId,
    bodyText,
    options,
    fetchFn,
  });
}
