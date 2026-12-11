/**
 * SuperBae Creative Hackathon - confirmation mailer that runs inside Google Sheets.
 *
 * The backend cannot send mail from its current host, so this sends from Google's own servers
 * instead. It watches the backup sheet and, for every row whose payment has been captured,
 * emails the participant their upload link and the WhatsApp group link - exactly once.
 *
 * SETUP (once):
 *   1. Open the sheet, then Extensions > Apps Script.
 *   2. Delete whatever is in Code.gs, paste this file in, and save.
 *   3. Check the CONFIG block below.
 *   4. Pick "setup" in the function dropdown, press Run, and approve the permissions Google
 *      asks for. That creates the log tab and a five-minute trigger.
 *   5. Pick "sendPendingConfirmations" and Run once to catch anyone already paid.
 *
 * What it writes: a separate "Mail Log" tab, and nothing else. The participant rows are left
 * untouched on purpose - the backend rewrites a whole row whenever a registration changes, so
 * a tracking column added beside the data would be blanked and everyone would be emailed twice.
 */

var CONFIG = {
  SHEET_NAME: '',                  // '' = the first tab, which is where the backend writes.
  LOG_SHEET_NAME: 'Mail Log',      // this script's own tab; created automatically
  UPLOAD_BASE_URL: 'https://hackathon.superbae.co/upload/',
  WHATSAPP_GROUP_URL: 'https://chat.whatsapp.com/GG06UOdGktZEJAY1vS9qHe?s=sh&p=a&iam=2',
  EVENT_NAME: 'SuperBae Creative Hackathon',
  CASH_PRIZE: '5,000',
  SUBJECT: 'You are in! SuperBae Creative Hackathon registration confirmed',

  // Send as this address instead of the account running the script. It must already be a
  // verified "Send mail as" alias in that Gmail account; leave blank to send as the owner.
  SEND_AS: '',

  // Column headers, exactly as the backend writes them.
  COL_NAME: 'Full Name',
  COL_EMAIL: 'Email Address',
  COL_CATEGORY: 'Hackathon Category',
  COL_PAYMENT_STATUS: 'Payment Status (Rs.99)',
  COL_REFERENCE: 'Checkout Reference',

  PAID_VALUE: 'Paid'               // what the backend writes once payment is captured
};

/** Run once from the editor: creates the log tab and the five-minute trigger. */
function setup() {
  getLogSheet_();

  // The backend writes through the Sheets API, which does not fire onEdit, so the sheet has to
  // be polled rather than reacted to.
  var exists = ScriptApp.getProjectTriggers().some(function (t) {
    return t.getHandlerFunction() === 'sendPendingConfirmations';
  });
  if (!exists) {
    ScriptApp.newTrigger('sendPendingConfirmations').timeBased().everyMinutes(5).create();
  }
  SpreadsheetApp.getActive().toast('Setup complete. Checking every 5 minutes.', 'SuperBae', 8);
}

/** Emails every paid participant who has not been emailed yet. */
function sendPendingConfirmations() {
  // Two overlapping runs would email somebody twice, so only one may run at a time.
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(30000)) {
    return;
  }

  try {
    var sheet = getDataSheet_();
    var values = sheet.getDataRange().getValues();
    if (values.length < 2) {
      return;
    }

    var headers = values[0];
    var col = {
      name: headers.indexOf(CONFIG.COL_NAME),
      email: headers.indexOf(CONFIG.COL_EMAIL),
      category: headers.indexOf(CONFIG.COL_CATEGORY),
      payment: headers.indexOf(CONFIG.COL_PAYMENT_STATUS),
      reference: headers.indexOf(CONFIG.COL_REFERENCE)
    };

    if (col.email < 0 || col.payment < 0 || col.reference < 0) {
      throw new Error('The sheet is missing one of "' + CONFIG.COL_EMAIL + '", "' +
        CONFIG.COL_PAYMENT_STATUS + '" or "' + CONFIG.COL_REFERENCE +
        '". Check the header names in CONFIG.');
    }

    var log = getLogSheet_();
    var alreadySent = sentReferences_(log);
    var sent = 0;

    for (var i = 1; i < values.length; i++) {
      var row = values[i];

      var reference = String(row[col.reference] || '').trim();
      if (!reference || alreadySent[reference]) {
        continue;                                    // no key, or already emailed
      }
      if (normalise_(row[col.payment]) !== normalise_(CONFIG.PAID_VALUE)) {
        continue;                                    // not paid yet
      }

      var email = String(row[col.email] || '').trim();
      if (!isEmail_(email)) {
        continue;
      }

      // The checkout reference, not the Unique ID column. On a host that rebuilds its disk the
      // SBH2026000N counter restarts from 1, so that column repeats across different people;
      // the reference is random and is already the value in their upload link.
      var displayId = reference;
      var name = String(row[col.name] || '').trim() || 'there';
      var category = String(col.category >= 0 ? row[col.category] : '').trim();

      try {
        sendOne_(email, name, displayId, category, reference);
        // Logged immediately, so a failure later in the sheet cannot resend what already went.
        log.appendRow([new Date(), reference, email, name, 'SENT', '']);
        alreadySent[reference] = true;
        SpreadsheetApp.flush();
        sent++;
      } catch (err) {
        log.appendRow([new Date(), reference, email, name, 'FAILED', String(err.message || err)]);
        SpreadsheetApp.flush();
      }
    }

    if (sent) {
      console.log('Sent ' + sent + ' confirmation email(s).');
    }
  } finally {
    lock.releaseLock();
  }
}

/**
 * Allows one participant to be emailed again: select any cell in their row first.
 * Their SENT entries in the log are marked RESEND so the next run picks them up.
 */
function resendSelectedRow() {
  var sheet = getDataSheet_();
  var active = SpreadsheetApp.getActiveSheet();
  if (active.getSheetId() !== sheet.getSheetId()) {
    SpreadsheetApp.getActive().toast('Switch to the participants tab first.', 'SuperBae', 6);
    return;
  }

  var rowNumber = active.getActiveRange().getRow();
  if (rowNumber < 2) {
    SpreadsheetApp.getActive().toast('Select a participant row first.', 'SuperBae', 6);
    return;
  }

  var headers = sheet.getRange(1, 1, 1, sheet.getLastColumn()).getValues()[0];
  var referenceColumn = headers.indexOf(CONFIG.COL_REFERENCE);
  if (referenceColumn < 0) {
    SpreadsheetApp.getActive().toast('No "' + CONFIG.COL_REFERENCE + '" column found.', 'SuperBae', 6);
    return;
  }

  var reference = String(sheet.getRange(rowNumber, referenceColumn + 1).getValue() || '').trim();
  if (!reference) {
    SpreadsheetApp.getActive().toast('That row has no checkout reference.', 'SuperBae', 6);
    return;
  }

  var log = getLogSheet_();
  var entries = log.getDataRange().getValues();
  var cleared = 0;
  for (var i = 1; i < entries.length; i++) {
    if (String(entries[i][1] || '').trim() === reference && entries[i][4] === 'SENT') {
      log.getRange(i + 1, 5).setValue('RESEND');
      cleared++;
    }
  }
  SpreadsheetApp.getActive().toast(
    cleared ? reference + ' will be emailed again within 5 minutes.'
            : reference + ' has not been emailed yet; it is already queued.',
    'SuperBae', 6);
}

/** Puts a SuperBae menu in the sheet's toolbar. */
function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu('SuperBae')
    .addItem('Send pending confirmations now', 'sendPendingConfirmations')
    .addItem('Resend to selected row', 'resendSelectedRow')
    .addToUi();
}

// -- internals ---------------------------------------------------------------

function sendOne_(email, name, displayId, category, reference) {
  var uploadUrl = reference ? CONFIG.UPLOAD_BASE_URL + encodeURIComponent(reference) : '';
  var options = {
    htmlBody: buildHtml_(name, displayId, category, uploadUrl),
    name: CONFIG.EVENT_NAME
  };
  if (CONFIG.SEND_AS) {
    options.from = CONFIG.SEND_AS;
  }
  GmailApp.sendEmail(email, CONFIG.SUBJECT, buildPlain_(name, displayId, category, uploadUrl), options);
}

function buildHtml_(name, displayId, category, uploadUrl) {
  var uploadBlock = uploadUrl
    ? '<p style="margin:0 0 10px"><strong>Upload your work</strong></p>' +
      '<p style="margin:0 0 18px;color:#444">This link is yours alone. It takes ZIP, PDF and Word files.</p>' +
      '<p style="margin:0 0 28px"><a href="' + uploadUrl + '" style="background:#4f46e5;color:#fff;' +
      'padding:12px 22px;border-radius:8px;text-decoration:none;display:inline-block">Upload my submission</a></p>'
    : '';

  return '' +
    '<div style="font-family:Segoe UI,Arial,sans-serif;max-width:560px;margin:auto;padding:28px;color:#111">' +
      '<h2 style="margin:0 0 6px">You are in, ' + escape_(name) + '.</h2>' +
      '<p style="margin:0 0 22px;color:#555">Your payment came through and your place at the ' +
        escape_(CONFIG.EVENT_NAME) + ' is confirmed.</p>' +
      '<table style="width:100%;border-collapse:collapse;margin:0 0 26px;font-size:14px">' +
        '<tr><td style="padding:8px 0;color:#666">Registration ID</td>' +
            '<td style="padding:8px 0;text-align:right"><strong>' + escape_(displayId) + '</strong></td></tr>' +
        (category ? '<tr><td style="padding:8px 0;color:#666">Category</td>' +
            '<td style="padding:8px 0;text-align:right">' + escape_(category) + '</td></tr>' : '') +
        '<tr><td style="padding:8px 0;color:#666">Prize pool</td>' +
            '<td style="padding:8px 0;text-align:right">Rs. ' + escape_(CONFIG.CASH_PRIZE) + '</td></tr>' +
      '</table>' +
      uploadBlock +
      '<p style="margin:0 0 10px"><strong>Join the participants group</strong></p>' +
      '<p style="margin:0 0 18px;color:#444">Timelines, announcements and the winner reveal go out here first.</p>' +
      '<p style="margin:0 0 30px"><a href="' + CONFIG.WHATSAPP_GROUP_URL + '" style="background:#25d366;' +
        'color:#fff;padding:12px 22px;border-radius:8px;text-decoration:none;display:inline-block">' +
        'Join the WhatsApp group</a></p>' +
      '<p style="margin:0;color:#888;font-size:12px">Keep this email. Your upload link stays valid ' +
        'until submissions close.</p>' +
    '</div>';
}

function buildPlain_(name, displayId, category, uploadUrl) {
  var lines = [
    'You are in, ' + name + '.',
    '',
    'Your payment came through and your place at the ' + CONFIG.EVENT_NAME + ' is confirmed.',
    '',
    'Registration ID: ' + displayId
  ];
  if (category) {
    lines.push('Category: ' + category);
  }
  lines.push('Prize pool: Rs. ' + CONFIG.CASH_PRIZE, '');
  if (uploadUrl) {
    lines.push('Upload your work (ZIP, PDF or Word):', uploadUrl, '');
  }
  lines.push('Join the participants WhatsApp group:', CONFIG.WHATSAPP_GROUP_URL, '',
             'Keep this email. Your upload link stays valid until submissions close.');
  return lines.join('\n');
}

function getDataSheet_() {
  var book = SpreadsheetApp.getActiveSpreadsheet();
  var sheet = CONFIG.SHEET_NAME ? book.getSheetByName(CONFIG.SHEET_NAME) : book.getSheets()[0];
  if (!sheet) {
    throw new Error('No sheet named "' + CONFIG.SHEET_NAME + '" in this spreadsheet.');
  }
  return sheet;
}

function getLogSheet_() {
  var book = SpreadsheetApp.getActiveSpreadsheet();
  var log = book.getSheetByName(CONFIG.LOG_SHEET_NAME);
  if (!log) {
    log = book.insertSheet(CONFIG.LOG_SHEET_NAME);
    log.appendRow(['Sent At', 'Checkout Reference', 'Email', 'Name', 'Status', 'Error']);
    log.getRange(1, 1, 1, 6).setFontWeight('bold');
    log.setFrozenRows(1);
  }
  return log;
}

/** Checkout references already emailed. A row marked RESEND is deliberately left out. */
function sentReferences_(log) {
  var seen = {};
  var entries = log.getDataRange().getValues();
  for (var i = 1; i < entries.length; i++) {
    if (entries[i][4] === 'SENT') {
      seen[String(entries[i][1] || '').trim()] = true;
    }
  }
  return seen;
}

function normalise_(value) {
  return String(value == null ? '' : value).trim().toLowerCase();
}

function isEmail_(value) {
  return /^[^@\s]+@[^@\s.]+\.[^@\s]+$/.test(value);
}

function escape_(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}
