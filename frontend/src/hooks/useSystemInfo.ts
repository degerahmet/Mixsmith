import { useQuery } from "@tanstack/react-query";

import { getSystemInfo } from "../api/system";

export function useSystemInfo() {
  return useQuery({
    queryKey: ["system"],
    queryFn: ({ signal }) => getSystemInfo(signal),
    staleTime: Infinity,
  });
}
