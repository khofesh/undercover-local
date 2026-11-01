export function ClaimView({ claimId }: Readonly<{ claimId: string }>) {
  return (
    <section className="panel">
      <h1 className="mono">{claimId}</h1>
    </section>
  );
}
