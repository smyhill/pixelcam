const inviteCode = document.querySelector('#invite-code');
const fragment = location.hash.slice(1);
if (/^[A-Za-z0-9_-]{43}$/.test(fragment)) {
  inviteCode.value = fragment;
  history.replaceState(null, '', location.pathname + location.search);
}
if (inviteCode.value) {
  document.querySelector('#invite-code-entry').hidden = true;
}
