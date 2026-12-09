import Skeleton from "@Components/RadixComponents/Skeleton";
import { m } from "@/paraglide/messages";
import { getRuntimeConfig } from "@/runtimeConfig";

const LOG_VIEWER_URL = getRuntimeConfig("VITE_LOG_VIEWER_URL", "");

export default function Instructions({
  projectData,
  isProjectDataLoading,
}: {
  projectData: Record<string, any>;
  isProjectDataLoading: boolean;
}) {
  return (
    <section className="instructions naxatw-py-5">
      {isProjectDataLoading ? (
        <Skeleton className="naxatw-h-full naxatw-w-full" />
      ) : (
        <p className="naxatw-animate-fade-up naxatw-text-body-md">
          {projectData?.per_task_instructions}
        </p>
      )}
      {LOG_VIEWER_URL && (
        <p className="naxatw-mt-6 naxatw-border-t naxatw-pt-4 naxatw-text-body-sm naxatw-text-gray-500">
          {m.individual_project_flight_log_hint()}{" "}
          <a
            href={LOG_VIEWER_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="naxatw-text-red naxatw-underline"
          >
            {m.individual_project_flight_log_link()}
          </a>
          .
        </p>
      )}
    </section>
  );
}
