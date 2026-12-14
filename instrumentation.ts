export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    try {
      const { startDaemon } = await import("./lib/daemon");
      await startDaemon();
    } catch {
      // The page still opens. Menus stay usable, and save explains that Python is missing.
    }
  }
}
