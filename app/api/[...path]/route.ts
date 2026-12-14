import { handlePublic } from "@/lib/public-cockpit";

async function proxy(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  return handlePublic(request, path);
}

export const GET = proxy;
export const POST = proxy;
