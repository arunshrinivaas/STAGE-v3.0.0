"use client";

import React, { Suspense, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { api } from "@/services/api";
import {
  CANONICAL_GMAIL_CALLBACK_PATH,
  DEFAULT_GMAIL_RETURN_PATH,
  consumeGmailOAuthReturnPath,
  getCanonicalGmailRedirectUri,
} from "@/lib/gmailOAuth";

type CallbackPhase = "processing" | "success" | "cancelled" | "error";

function GmailOAuthCallbackInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const processedRef = useRef(false);

  const [phase, setPhase] = useState<CallbackPhase>("processing");
  const [message, setMessage] = useState<string>(
    "Completing your Gmail connection with STAGE..."
  );
  const [connectedEmail, setConnectedEmail] = useState<string | null>(null);
  const [returnPath, setReturnPath] = useState<string>(DEFAULT_GMAIL_RETURN_PATH);

  useEffect(() => {
    if (processedRef.current) return;
    processedRef.current = true;

    const code = searchParams.get("code");
    const state = searchParams.get("state");
    const oauthError = searchParams.get("error");

    // Strip sensitive OAuth query parameters from browser history immediately
    if (typeof window !== "undefined") {
      window.history.replaceState({}, "", CANONICAL_GMAIL_CALLBACK_PATH);
    }

    const destination = consumeGmailOAuthReturnPath();
    setReturnPath(destination);

    if (oauthError) {
      setPhase("cancelled");
      setMessage(
        "Gmail connection was cancelled or denied. No email access was granted."
      );
      return;
    }

    if (!code || !state || code.trim().length < 2 || state.trim().length < 8) {
      setPhase("error");
      setMessage(
        "Missing or malformed Gmail OAuth callback parameters. Please try connecting again."
      );
      return;
    }

    let redirectUri = "";
    try {
      redirectUri = getCanonicalGmailRedirectUri();
    } catch {
      setPhase("error");
      setMessage("Unable to determine callback origin. Please try connecting again.");
      return;
    }

    let timer: ReturnType<typeof setTimeout> | undefined;
    api
      .completeGmailOAuth({ code, redirectUri, state })
      .then((account) => {
        setConnectedEmail(account.account_email);
        setPhase("success");
        setMessage(`Connected Gmail account ${account.account_email}. Returning you to STAGE...`);
        timer = setTimeout(() => {
          router.replace(destination);
        }, 600);
      })
      .catch((err: any) => {
        setPhase("error");
        setMessage(
          err?.message ||
            "Failed to verify Gmail OAuth connection. Please return and try again."
        );
      });

    return () => {
      if (timer) clearTimeout(timer);
    };
  }, [router, searchParams]);

  return (
    <main className="min-h-screen bg-[#FAF8F4] flex items-center justify-center p-6">
      <div
        data-testid="gmail-oauth-callback-card"
        className="w-full max-w-md rounded-2xl border border-[#E2DDD2] bg-white p-6 space-y-4 shadow-sm"
      >
        <div className="text-[11px] font-bold uppercase tracking-wider text-[#C85A32]">
          STAGE · Gmail OAuth2
        </div>

        <h1 className="text-lg font-bold text-[#191817]">
          {phase === "processing" && "Connecting Gmail..."}
          {phase === "success" && "Gmail Connected"}
          {phase === "cancelled" && "Gmail Connection Cancelled"}
          {phase === "error" && "Gmail Connection Failed"}
        </h1>

        <p
          data-testid="gmail-oauth-callback-message"
          role={phase === "error" || phase === "cancelled" ? "alert" : "status"}
          className={`text-sm rounded-xl p-3 border ${
            phase === "success"
              ? "bg-emerald-50 border-emerald-200 text-emerald-900"
              : phase === "cancelled"
              ? "bg-amber-50 border-amber-200 text-amber-900"
              : phase === "error"
              ? "bg-red-50 border-red-200 text-red-900"
              : "bg-[#FAF8F4] border-[#E8E5DC] text-[#4A463F]"
          }`}
        >
          {message}
        </p>

        {connectedEmail && (
          <div className="text-xs text-[#6B655B]">
            Authorized account:{" "}
            <span className="font-semibold text-[#191817]">{connectedEmail}</span>
          </div>
        )}

        {phase !== "processing" && (
          <div className="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              data-testid="gmail-oauth-return-btn"
              onClick={() => router.replace(returnPath)}
              className="px-4 py-2 rounded-lg bg-[#191817] hover:bg-[#C85A32] text-white text-xs font-semibold"
            >
              Return to STAGE
            </button>
          </div>
        )}
      </div>
    </main>
  );
}

export default function GmailOAuthCallbackPage() {
  return (
    <Suspense
      fallback={
        <main className="min-h-screen bg-[#FAF8F4] flex items-center justify-center p-6">
          <div className="w-full max-w-md rounded-2xl border border-[#E2DDD2] bg-white p-6 text-sm text-[#6B655B]">
            Completing your Gmail connection with STAGE...
          </div>
        </main>
      }
    >
      <GmailOAuthCallbackInner />
    </Suspense>
  );
}
