import { getAuth, handle } from "@/lib/auth";

const answer = (request: Request) => handle(getAuth(), request);

export { answer as GET, answer as POST };
