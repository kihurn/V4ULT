import { DotText } from "./components/DotText";
import { PixelBackground } from "./components/PixelBackground";

export default function App() {
  return (
    <>
      <PixelBackground />
      <main className="login-page">
        <section className="glass login-card">
          <h1>
            <DotText text="V4ULT" />
          </h1>
          <p className="muted">The dashboard is being rebuilt.</p>
        </section>
      </main>
    </>
  );
}
