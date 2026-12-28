import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, errorMessage } from "../api";
import { formatDate } from "../format";
import type { TelegramLink, User } from "../types";
import { useToast } from "./Toast";

export default function TelegramCard() {
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [telegramLink, setTelegramLink] = useState<TelegramLink | null>(null);

  const me = useQuery<User>({
    queryKey: ["me"],
    queryFn: () => api<User>("/users/me"),
  });

  const createLink = useMutation({
    mutationFn: () => api<TelegramLink>("/users/me/telegram/link", { method: "POST" }),
    onSuccess: (data) => setTelegramLink(data),
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const unlink = useMutation({
    mutationFn: () => api("/users/me/telegram/link", { method: "DELETE" }),
    onSuccess: () => {
      setTelegramLink(null);
      queryClient.invalidateQueries({ queryKey: ["me"] });
    },
  });

  return (
    <section className="card telegram-card">
      <div className="row-between">
        <div className="section-head compact">
          <span className="icon-tile" aria-hidden="true">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.7"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="m21 4-9 16-3-7-7-3 19-6Z" />
              <path d="m9 13 6-5" />
            </svg>
          </span>
          <div>
            <h2>Telegram notifications</h2>
            {me.data?.tg_id ? (
              <p className="muted section-subtitle">
                Linked to Telegram account {me.data.tg_id}.
              </p>
            ) : (
              <p className="muted section-subtitle">
                Link Telegram to receive change notifications.
              </p>
            )}
          </div>
        </div>
        <div className="row-actions">
          {me.data?.tg_id ? (
            <button
              className="btn"
              onClick={() => unlink.mutate()}
              disabled={unlink.isPending}
            >
              Unlink
            </button>
          ) : (
            <button
              className="btn"
              onClick={() => createLink.mutate()}
              disabled={createLink.isPending}
            >
              {createLink.isPending ? "Generating..." : "Link Telegram"}
            </button>
          )}
          <button className="btn btn-ghost" onClick={() => me.refetch()}>
            Refresh status
          </button>
        </div>
      </div>
      {telegramLink ? (
        <div className="alert info">
          Open{" "}
          <a href={telegramLink.deep_link} target="_blank" rel="noreferrer">
            {telegramLink.deep_link}
          </a>{" "}
          and press Start in the bot. The link expires at{" "}
          {formatDate(telegramLink.expires_at)}.
        </div>
      ) : null}
    </section>
  );
}
