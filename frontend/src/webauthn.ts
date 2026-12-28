import type {
  PasskeyLoginOptions,
  PasskeyRegistrationOptions,
  WebAuthnCredentialJson,
} from "./types";

function base64UrlToBuffer(value: string): ArrayBuffer {
  const padding = "=".repeat((4 - (value.length % 4)) % 4);
  const binary = atob(value.replace(/-/g, "+").replace(/_/g, "/") + padding);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index++) {
    bytes[index] = binary.charCodeAt(index);
  }
  return bytes.buffer;
}

function bufferToBase64Url(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function passkeysSupported(): boolean {
  return (
    typeof window !== "undefined" &&
    "PublicKeyCredential" in window &&
    typeof navigator.credentials !== "undefined"
  );
}

function serializeCredential(
  credential: PublicKeyCredential,
  transports?: string[],
): WebAuthnCredentialJson {
  const response = credential.response as
    | AuthenticatorAttestationResponse
    | AuthenticatorAssertionResponse;
  const serialized: Record<string, string | string[] | undefined> = {
    clientDataJSON: bufferToBase64Url(response.clientDataJSON),
  };
  if ("attestationObject" in response) {
    serialized.attestationObject = bufferToBase64Url(response.attestationObject);
  }
  if ("authenticatorData" in response) {
    serialized.authenticatorData = bufferToBase64Url(response.authenticatorData);
  }
  if ("signature" in response) {
    serialized.signature = bufferToBase64Url(response.signature);
  }
  if ("userHandle" in response && response.userHandle) {
    serialized.userHandle = bufferToBase64Url(response.userHandle);
  }
  if (transports && transports.length) {
    serialized.transports = transports;
  }
  return {
    id: credential.id,
    rawId: bufferToBase64Url(credential.rawId),
    type: "public-key",
    response: serialized,
  };
}

export async function createPasskey(
  options: PasskeyRegistrationOptions,
): Promise<WebAuthnCredentialJson> {
  if (!passkeysSupported()) {
    throw new Error("This browser does not support passkeys");
  }
  const publicKey: PublicKeyCredentialCreationOptions = {
    challenge: base64UrlToBuffer(options.challenge),
    rp: options.rp,
    user: {
      ...options.user,
      id: base64UrlToBuffer(options.user.id),
    },
    pubKeyCredParams: options.pubKeyCredParams,
    timeout: options.timeout,
    attestation: options.attestation,
    authenticatorSelection: options.authenticatorSelection,
    excludeCredentials: options.excludeCredentials.map((item) => ({
      id: base64UrlToBuffer(String(item.id)),
      type: item.type,
      transports: item.transports,
    })),
  };
  const credential = (await navigator.credentials.create({
    publicKey,
  })) as PublicKeyCredential | null;
  if (!credential) throw new Error("Passkey creation was cancelled");
  const transports =
    "getTransports" in credential.response
      ? (credential.response as AuthenticatorAttestationResponse).getTransports()
      : undefined;
  return serializeCredential(credential, transports);
}

export async function getPasskeyAssertion(
  options: PasskeyLoginOptions,
): Promise<WebAuthnCredentialJson> {
  if (!passkeysSupported()) {
    throw new Error("This browser does not support passkeys");
  }
  const publicKey: PublicKeyCredentialRequestOptions = {
    challenge: base64UrlToBuffer(options.challenge),
    rpId: options.rpId,
    timeout: options.timeout,
    userVerification: options.userVerification,
    allowCredentials: options.allowCredentials.map((item) => ({
      id: base64UrlToBuffer(String(item.id)),
      type: item.type,
      transports: item.transports,
    })),
  };
  const credential = (await navigator.credentials.get({
    publicKey,
  })) as PublicKeyCredential | null;
  if (!credential) throw new Error("Passkey sign-in was cancelled");
  return serializeCredential(credential);
}
