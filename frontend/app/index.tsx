import { Redirect } from "expo-router";
import { ActivityIndicator, View } from "react-native";

import { useAuth } from "@/src/auth";
import { useTheme } from "@/src/theme";

export default function Index() {
  const { ready, user } = useAuth();
  const { colors } = useTheme();
  if (!ready)
    return (
      <View
        style={{
          flex: 1,
          alignItems: "center",
          justifyContent: "center",
          backgroundColor: colors.surface,
        }}
      >
        <ActivityIndicator color={colors.brandSecondary} />
      </View>
    );
  return <Redirect href={!user ? "/login" : user.role === "super_admin" ? "/super-admin" : "/(tabs)"} />;
}
