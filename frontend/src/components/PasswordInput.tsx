import {
  ComponentPropsWithoutRef,
  ReactNode,
  useId,
  useState,
} from "react";
import { EyeIcon, EyeOffIcon } from "./Icons";

interface PasswordInputProps
  extends Omit<ComponentPropsWithoutRef<"input">, "type" | "id"> {
  label: ReactNode;
  id?: string;
}

/**
 * Labeled password field with a show/hide toggle. The label is linked with
 * htmlFor so screen readers (and tests) still see the plain label text.
 */
export default function PasswordInput({
  label,
  id,
  ...inputProps
}: PasswordInputProps) {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const [visible, setVisible] = useState(false);

  return (
    <div className="form-field">
      <label className="field-label" htmlFor={inputId}>
        {label}
      </label>
      <div className="password-field">
        <input
          {...inputProps}
          id={inputId}
          type={visible ? "text" : "password"}
        />
        <button
          type="button"
          className="password-toggle"
          onClick={() => setVisible((value) => !value)}
          aria-label={visible ? "Hide characters" : "Show characters"}
          aria-pressed={visible}
          title={visible ? "Hide characters" : "Show characters"}
        >
          {visible ? <EyeOffIcon /> : <EyeIcon />}
        </button>
      </div>
    </div>
  );
}
