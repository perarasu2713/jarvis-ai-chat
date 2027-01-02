// Jarvis password-reset mail relay (Google Apps Script).
// Sends Jarvis's reset emails from YOUR Gmail over HTTPS, so it works on
// cloud hosts that block email ports. Free: about 100 emails a day.
//
// 1. Open https://script.google.com, click "New project", paste this file.
// 2. Replace the SECRET below with a long random text (keep it private).
// 3. Deploy > New deployment > type "Web app":
//      Execute as: Me      Who has access: Anyone
//    Authorize when asked, then copy the Web app URL.
// 4. In Render, set GMAIL_RELAY_URL to that URL and GMAIL_RELAY_SECRET to the
//    same secret.

const SECRET = 'PASTE-A-LONG-RANDOM-SECRET-HERE';

function doPost(e) {
  var body;
  try {
    body = JSON.parse(e.postData.contents);
  } catch (err) {
    return ContentService.createTextOutput('bad request');
  }
  if (!body || body.secret !== SECRET || SECRET.indexOf('PASTE-') === 0) {
    return ContentService.createTextOutput('forbidden');
  }
  MailApp.sendEmail({
    to: String(body.to),
    subject: String(body.subject || 'Jarvis'),
    body: String(body.text || ''),
    htmlBody: String(body.html || body.text || ''),
    name: 'Jarvis',
  });
  return ContentService.createTextOutput('ok');
}
