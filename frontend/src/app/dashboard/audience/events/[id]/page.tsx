"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { api } from "@/services/api";
import { useStageStore } from "@/context/StageStoreContext";
import { AudienceBooking, DigitalPassItem, PerformanceEvent, VenueViewHold } from "@/types";
import { VenueViewAudienceViewer } from "@/components/venueview/VenueViewAudienceViewer";
import { AutonomousJourneyPanel } from "@/components/journeys/AutonomousJourneyPanel";

export default function AudienceEventSeatSelectionPage() {
  const params = useParams<{ id: string }>();
  const eventId = params?.id || "";
  const { currentUser, events } = useStageStore();

  const [event, setEvent] = useState<PerformanceEvent | null>(null);
  const [hasVenueLayout, setHasVenueLayout] = useState(true);
  const [activeHold, setActiveHold] = useState<VenueViewHold | null>(null);
  const [heldSeatLabels, setHeldSeatLabels] = useState<string[]>([]);

  // Checkout state
  const [attendeeName, setAttendeeName] = useState(currentUser?.name || "Audience Member");
  const [attendeeEmail, setAttendeeEmail] = useState(currentUser?.email || "audience@example.com");
  const [paymentMethod, setPaymentMethod] = useState<"upi" | "credit_card" | "debit_card" | "net_banking" | "digital_wallet">("upi");
  const [simulatedOutcome, setSimulatedOutcome] = useState<"successful" | "failed">("successful");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [checkoutError, setCheckoutError] = useState<string | null>(null);
  const [confirmedResult, setConfirmedResult] = useState<{
    booking: AudienceBooking;
    passes: DigitalPassItem[];
  } | null>(null);

  useEffect(() => {
    if (currentUser) {
      setAttendeeName(currentUser.name);
      setAttendeeEmail(currentUser.email);
    }
  }, [currentUser]);

  const loadEvent = useCallback(async () => {
    if (!eventId) return;
    const fromStore = events.find((e) => e.id === eventId) || null;
    if (fromStore) {
      setEvent(fromStore);
      return;
    }
    try {
      const allEvents = await api.getEvents();
      setEvent(allEvents.find((e) => e.id === eventId) || null);
    } catch {
      setEvent(null);
    }
  }, [eventId, events]);

  useEffect(() => {
    loadEvent();
  }, [loadEvent]);

  const handleConfirmBooking = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!eventId) return;
    setIsSubmitting(true);
    setCheckoutError(null);
    try {
      const ticketCount = activeHold ? activeHold.quantity : 1;
      const totalAmt = activeHold ? Number(activeHold.total_amount) : undefined;
      const res = await api.createV3Booking({
        eventId,
        ticketCount,
        attendeeName,
        attendeeEmail,
        paymentMethod: totalAmt === 0 ? undefined : paymentMethod,
        paymentAmount: totalAmt,
        simulatedOutcome: totalAmt === 0 ? undefined : simulatedOutcome,
        idempotencyKey: `bk-vv-${eventId}-${Date.now()}`,
        holdId: activeHold?.id,
      });
      setConfirmedResult(res);
      setActiveHold(null);
    } catch (err: any) {
      setCheckoutError(err?.message || "Booking failed.");
      // Release hold if simulated payment failed so seats return cleanly
      if (activeHold && simulatedOutcome === "failed") {
        try {
          await api.releaseEventSeatHold(activeHold.id);
          setActiveHold(null);
        } catch {
          // Ignore release error
        }
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  if (hasVenueLayout && !confirmedResult && !activeHold) {
    return (
      <div className="fixed inset-0 z-40 w-screen h-[100dvh] bg-[#0c0e14] overflow-hidden">
        <VenueViewAudienceViewer
          eventId={eventId}
          immersive
          eventTitle={event ? `${event.title} · ${event.location.venueName}` : undefined}
          backHref="/dashboard/audience"
          onNoLayoutFallback={() => setHasVenueLayout(false)}
          onHoldConfirmedForCheckout={(hold, labels) => {
            setActiveHold(hold);
            setHeldSeatLabels(labels);
            setCheckoutError(null);
          }}
        />
      </div>
    );
  }

  return (
    <div className="max-w-6xl mx-auto px-4 sm:px-6 py-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 bg-white border border-[#E8E5DC] rounded-xl p-4">
        <div>
          <Link href="/dashboard/audience" className="text-xs font-medium text-[#C85A32] hover:underline">
            ← Back to Audience Dashboard
          </Link>
          <h1 className="text-xl font-bold text-[#191817] mt-1">
            {event ? event.title : `Event ${eventId}`}
          </h1>
          {event && (
            <p className="text-xs text-[#6B655B]">
              {event.date} · {event.time} · {event.location.venueName}, {event.location.city}
            </p>
          )}
        </div>
      </div>

      {confirmedResult ? (
        <>
        <div className="bg-emerald-50 border border-emerald-200 rounded-xl p-6 space-y-3">
          <h2 className="text-lg font-bold text-emerald-900">
            Reservation Confirmed — {confirmedResult.booking.bookingCode}
          </h2>
          <p className="text-sm text-emerald-800">
            Issued {confirmedResult.passes.length} digital pass(es). Total paid: ₹
            {confirmedResult.booking.totalPaid}.
          </p>
          <ul className="space-y-1 text-xs font-mono text-emerald-900">
            {confirmedResult.passes.map((p) => (
              <li key={p.id}>
                Pass {p.passId || p.id} · Status: {p.status}
              </li>
            ))}
          </ul>
          <Link
            href="/dashboard/audience"
            className="inline-block px-4 py-2 rounded-lg text-xs font-semibold bg-emerald-700 text-white"
          >
            View My Passes
          </Link>
        </div>
        <div className="mt-4">
          <AutonomousJourneyPanel bookingId={confirmedResult.booking.id} />
        </div>
        </>
      ) : (
        <>
          {hasVenueLayout && (
            <section className="bg-white border border-[#E8E5DC] rounded-xl p-4 space-y-3">
              <h2 className="text-sm font-bold text-[#191817]">
                Interactive VenueView — 2D Map, 3D Auditorium Twin &amp; Seat Explorer
              </h2>
              <VenueViewAudienceViewer
                eventId={eventId}
                onNoLayoutFallback={() => setHasVenueLayout(false)}
                onHoldConfirmedForCheckout={(hold, labels) => {
                  setActiveHold(hold);
                  setHeldSeatLabels(labels);
                  setCheckoutError(null);
                }}
              />
            </section>
          )}

          {(activeHold || !hasVenueLayout) && (
            <form
              onSubmit={handleConfirmBooking}
              className="bg-white border border-[#E8E5DC] rounded-xl p-5 space-y-4 max-w-xl"
            >
              <h2 className="text-base font-bold text-[#191817]">Reservation Summary & Checkout</h2>

              {activeHold && (
                <div className="bg-[#FAF8F4] border border-[#E2DDD2] rounded-lg p-3 text-xs space-y-1">
                  <div className="font-semibold">
                    Held Passes: {activeHold.quantity}{" "}
                    {heldSeatLabels.length > 0 ? `(${heldSeatLabels.join(", ")})` : "(General Admission)"}
                  </div>
                  <div>
                    Authoritative Total:{" "}
                    <strong>
                      {Number(activeHold.total_amount) > 0 ? `₹${activeHold.total_amount}` : "Free RSVP"}
                    </strong>
                  </div>
                </div>
              )}

              {checkoutError && (
                <div role="alert" className="px-3 py-2 rounded-lg bg-red-50 border border-red-200 text-xs text-red-800">
                  {checkoutError}
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label htmlFor="vv-chk-name" className="block text-xs font-medium text-[#4A463F] mb-1">
                    Attendee Name
                  </label>
                  <input
                    id="vv-chk-name"
                    type="text"
                    required
                    value={attendeeName}
                    onChange={(e) => setAttendeeName(e.target.value)}
                    className="w-full border border-[#D6CFC2] rounded-lg px-3 py-2 text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="vv-chk-email" className="block text-xs font-medium text-[#4A463F] mb-1">
                    Attendee Email
                  </label>
                  <input
                    id="vv-chk-email"
                    type="email"
                    required
                    value={attendeeEmail}
                    onChange={(e) => setAttendeeEmail(e.target.value)}
                    className="w-full border border-[#D6CFC2] rounded-lg px-3 py-2 text-sm"
                  />
                </div>
              </div>

              {(!activeHold || Number(activeHold.total_amount) > 0) && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label htmlFor="vv-chk-method" className="block text-xs font-medium text-[#4A463F] mb-1">
                      Payment Method
                    </label>
                    <select
                      id="vv-chk-method"
                      value={paymentMethod}
                      onChange={(e) => setPaymentMethod(e.target.value as any)}
                      className="w-full border border-[#D6CFC2] rounded-lg px-3 py-2 text-sm bg-white"
                    >
                      <option value="upi">UPI</option>
                      <option value="credit_card">Credit Card</option>
                      <option value="debit_card">Debit Card</option>
                      <option value="net_banking">Net Banking</option>
                      <option value="digital_wallet">Digital Wallet</option>
                    </select>
                  </div>
                  <div>
                    <label htmlFor="vv-chk-outcome" className="block text-xs font-medium text-[#4A463F] mb-1">
                      Simulated Payment Outcome
                    </label>
                    <select
                      id="vv-chk-outcome"
                      value={simulatedOutcome}
                      onChange={(e) => setSimulatedOutcome(e.target.value as any)}
                      className="w-full border border-[#D6CFC2] rounded-lg px-3 py-2 text-sm bg-white"
                    >
                      <option value="successful">Successful</option>
                      <option value="failed">Simulated Failure</option>
                    </select>
                  </div>
                </div>
              )}

              <button
                type="submit"
                disabled={isSubmitting}
                className="px-5 py-2.5 rounded-lg text-sm font-semibold bg-[#C85A32] text-white hover:bg-[#B24D28] disabled:opacity-50"
              >
                {isSubmitting ? "Processing..." : "Confirm Reservation"}
              </button>
            </form>
          )}
        </>
      )}
    </div>
  );
}

