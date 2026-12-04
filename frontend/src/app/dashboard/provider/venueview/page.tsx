"use client";

import React from "react";
import Link from "next/link";
import { useStageStore } from "@/context/StageStoreContext";
import { VenueViewEditor } from "@/components/venueview/VenueViewEditor";

export default function VenueViewEditorPage() {
  const { currentUser } = useStageStore();

  const isAuthorized =
    currentUser && (currentUser.role === "provider" || currentUser.role === "admin");

  if (!isAuthorized) {
    return (
      <div className="max-w-3xl mx-auto px-4 py-12">
        <div className="bg-white border border-[#E8E5DC] rounded-xl p-6 space-y-3">
          <h1 className="text-lg font-bold text-[#191817]">Provider or Admin Access Required</h1>
          <p className="text-sm text-[#6B655B]">
            The VenueView Visual Layout Editor is restricted to venue providers and administrators.
          </p>
          <Link
            href="/dashboard"
            className="inline-block px-4 py-2 rounded-lg text-sm font-medium bg-[#191817] text-white"
          >
            Return to Dashboard
          </Link>
        </div>
      </div>
    );
  }

  return <VenueViewEditor />;
}
