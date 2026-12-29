export function reportStartupFailure(): void {
  // Never send the exception, URL or fragment into the recovery UI.
  window.dispatchEvent(new Event('fh:startup-failed'));
}
