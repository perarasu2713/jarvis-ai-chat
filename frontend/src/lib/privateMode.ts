/** Whether Private mode is on (files and voice stay on this computer). */
export function isPrivateOn(): boolean {
  try {
    return localStorage.getItem('openjarvis-private-v2') === 'on';
  } catch {
    return false;
  }
}
