// Calls all listeners. One that fails, such as that of an extension, must not keep the news from the others.
export function tell(listeners) {
  for (const listener of [...listeners]) {
    try {
      listener();
    } catch (error) {
      console.error(error);
    }
  }
}
