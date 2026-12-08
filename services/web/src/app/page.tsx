import { ChatShell } from "@/components/chat-shell";
import { Button } from "@/components/ui/button";

const EXAMPLES = [
  "להגיע לקניון עזריאלי עד 9",
  "מדיזנגוף סנטר, עכשיו",
  "הכי פחות הליכה לתחנה המרכזית",
];

export default function Home() {
  return (
    <ChatShell>
      {/* mt-auto keeps the opening near the input, and still lets a short screen scroll. */}
      <div className="mt-auto flex flex-col gap-5">
        <div className="flex flex-col gap-3">
          <h1 className="font-heading text-[2.5rem] leading-[1.1]">לאן נוסעים?</h1>
          <p className="max-w-[19rem] text-[1.0625rem] text-ink-soft">
            כתבו לאן ומתי. Punto יגיד אם האוטובוס באמת בדרך, וכמה לסמוך על הדקות.
          </p>
        </div>
        <ul className="flex flex-col gap-2.5">
          {EXAMPLES.map((example) => (
            <li key={example}>
              <Button
                type="button"
                variant="outline"
                className="h-auto min-h-12 w-full justify-start border-[1.5px] bg-white px-4 text-start text-base font-normal whitespace-normal"
              >
                {example}
              </Button>
            </li>
          ))}
        </ul>
        <p className="text-sm text-ink-soft">אם תאשרו מיקום, נצא ממנו. אחרת נשאל מאיפה.</p>
      </div>
    </ChatShell>
  );
}
