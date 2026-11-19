"use client";

import { useEffect, useRef } from "react";
import { isoToJalaliSlash, jalaliSlashToIso } from "@/lib/jalali";
import { ensureJalaliDatepicker } from "@/lib/jalali-datepicker";
import "@majidh1/jalalidatepicker/dist/jalalidatepicker.min.css";

type Props = {
  startValue: string;
  endValue: string;
  onChange: (start: string, end: string) => void;
  label?: string;
};

const RANGE_SEPARATOR = " تا ";

export function PersianDateRangeField({
  startValue,
  endValue,
  onChange,
  label = "بازه زمانی"
}: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;

  const startDisplay = isoToJalaliSlash(startValue);
  const endDisplay = isoToJalaliSlash(endValue);
  const display = startDisplay
    ? `${startDisplay}${endDisplay ? `${RANGE_SEPARATOR}${endDisplay}` : ""}`
    : "";

  useEffect(() => {
    void ensureJalaliDatepicker();
  }, []);

  async function openPicker() {
    const api = await ensureJalaliDatepicker();
    const input = inputRef.current;
    if (api && input) api.show(input);
  }

  useEffect(() => {
    const input = inputRef.current;
    if (input && input.value !== display) input.value = display;
  }, [display]);

  useEffect(() => {
    const input = inputRef.current;
    if (!input) return;
    const pickerInput = input;

    function emit() {
      const raw = pickerInput.value.trim();
      if (!raw) {
        onChangeRef.current("", "");
        return;
      }

      const dates = raw.split(RANGE_SEPARATOR);
      onChangeRef.current(
        jalaliSlashToIso(dates[0] || ""),
        dates.length > 1 ? jalaliSlashToIso(dates[1] || "") : ""
      );
    }

    input.addEventListener("jdp:change", emit);
    input.addEventListener("change", emit);
    input.addEventListener("input", emit);
    return () => {
      input.removeEventListener("jdp:change", emit);
      input.removeEventListener("change", emit);
      input.removeEventListener("input", emit);
      window.jalaliDatepicker?.hide();
    };
  }, []);

  return (
    <label className="persian-date-field">
      {label}
      <div className="persian-date-row persian-date-range-row">
        {startDisplay ? <span className="persian-date-range-prefix">از</span> : null}
        <input
          ref={inputRef}
          data-jdp
          data-jdp-mode="range"
          data-jdp-only-date
          className="persian-date-input"
          dir="rtl"
          placeholder="از تاریخ شروع تا تاریخ پایان"
          defaultValue={display}
          autoComplete="off"
          readOnly
          onFocus={() => {
            void openPicker();
          }}
        />
      </div>
    </label>
  );
}
