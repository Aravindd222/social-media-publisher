import { useState, useEffect } from "react";
import {
  TrashIcon,
  PencilIcon,
} from "@heroicons/react/24/outline";
import { connectInstagram, deleteSocialAccount, initLinkedInOAuth } from "../api/social";
import { getSocialStatus } from "../api/posts";

function PlatformCard({
  platform,
  connected,
  username,
  connectHandler,
  subtitle,
  editingPlatform,
  onStartEdit,
  onRemoveAccount,
}) {

  const editing = editingPlatform === platform;

  return (

    <div className="flex justify-between items-center border rounded-xl p-4 hover:shadow-sm transition  flex-justify-center">

      <div>

        <p className="font-semibold capitalize">
          {platform}
        </p>

        <p className="text-sm text-gray-500">
          {subtitle}
        </p>


        {connected && !editing && (
          <p className="text-xs text-gray-400 mt-1">
            Account: {username}
          </p>
        )}



      </div>



      <div className="flex gap-2">

        {connected ? (
          <>
            <button
              onClick={()=>onStartEdit(platform)}
              className="border p-2 rounded hover:bg-gray-100"
            >
              <PencilIcon className="h-4 w-4"/>
            </button>

            <button
              onClick={()=>onRemoveAccount(platform)}
              className="border p-2 rounded text-red-600 hover:bg-red-50"
            >
              <TrashIcon className="h-4 w-4"/>
            </button>
          </>
        ) : (
          <button
            onClick={connectHandler}
            className="bg-indigo-600 text-white px-4 py-2 rounded-lg"
          >
            Connect
          </button>
        )}

      </div>

    </div>

  );

}

export default function Settings() {

  const [linkedinConnected, setLinkedinConnected] = useState(false);
  const [instagramConnected, setInstagramConnected] = useState(false);
  const [linkedinNeedsReconnect, setLinkedinNeedsReconnect] = useState(false);
  const [instagramNeedsReconnect, setInstagramNeedsReconnect] = useState(false);
  const [linkedinExpiringSoon, setLinkedinExpiringSoon] = useState(false);
  const [instagramExpiringSoon, setInstagramExpiringSoon] = useState(false);

  const [linkedinUsername, setLinkedinUsername] = useState("john-doe");
  const [instagramUsername, setInstagramUsername] = useState("@johndoe");

  const [editingPlatform, setEditingPlatform] = useState(null);

  const [showInstagramForm, setShowInstagramForm] = useState(false);

  const [accessToken, setAccessToken] = useState("");
  const [userId, setUserId] = useState("");


  /*
  LOAD STATUS
  */
  useEffect(() => {

    getSocialStatus()
      .then((data) => {

        setLinkedinConnected(data.linkedin_connected);
        setInstagramConnected(data.instagram_connected);
        setLinkedinNeedsReconnect(Boolean(data.linkedin_needs_reconnect));
        setInstagramNeedsReconnect(Boolean(data.instagram_needs_reconnect));
        const soonMs = 24 * 60 * 60 * 1000;
        const nowMs = Date.now();
        setLinkedinExpiringSoon(
          Boolean(
            data.linkedin_expires_at &&
              new Date(data.linkedin_expires_at).getTime() - nowMs < soonMs
          )
        );
        setInstagramExpiringSoon(
          Boolean(
            data.instagram_expires_at &&
              new Date(data.instagram_expires_at).getTime() - nowMs < soonMs
          )
        );

      })
      .catch(console.error);

  }, []);



  /*
  LINKEDIN CONNECT
  */
  async function connectLinkedIn() {
    try {
      const { auth_url } = await initLinkedInOAuth();
      window.location.href = auth_url;
    } catch {
      alert("Failed to initialize LinkedIn connection");
    }
  }
  



  /*
  INSTAGRAM CONNECT
  */
  async function handleInstagramSubmit(e) {

    e.preventDefault();

    if (!accessToken || !userId) {
      alert("Instagram Access Token and User ID required");
      return;
    }

    try {

      await connectInstagram({
        access_token: accessToken,
        ig_user_id: userId,
      });

      setInstagramConnected(true);
      setShowInstagramForm(false);

      alert("Instagram connected");

    } catch {

      alert("Invalid credentials");

    }

  }



  /*
  START EDIT
  */
function startEdit(platform) {

  setEditingPlatform(platform);

  if (platform === "instagram") {
    setShowInstagramForm(true);
  }

  if (platform === "linkedin") {
    connectLinkedIn(); // OAuth reconnect
  }

}



  /*
  DELETE ACCOUNT
  */
 

async function removeAccount(platform) {

  const confirmDelete = window.confirm(
    `Remove ${platform} account?`
  );

  if (!confirmDelete) return;
  

  try {

    await deleteSocialAccount(platform);

    if (platform === "linkedin") {
      setLinkedinConnected(false);
      setLinkedinUsername("");
    }

   if (platform === "instagram") {
  setInstagramConnected(false);
  setInstagramUsername("");
}

    alert(`${platform} account removed`);

  } catch {

    alert("Failed to remove account");

  }

}



  return (

    <div className="max-w-2xl mx-auto space-y-6 ">


      {/* PLATFORM SETTINGS */}

      <div className="bg-white rounded-xl shadow overflow-hidden">

        <div className="bg-indigo-600 text-white px-6 py-4">

          <h2 className="font-semibold text-lg">
            Platform Settings
          </h2>
          <p className="text-sm opacity-80">
            Manage your social media connections
          </p>

        </div>


        <div className="p-6 space-y-4">

          {(linkedinNeedsReconnect || instagramNeedsReconnect) && (
            <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
              Reconnect required:{" "}
              {[
                linkedinNeedsReconnect ? "LinkedIn" : null,
                instagramNeedsReconnect ? "Instagram" : null,
              ]
                .filter(Boolean)
                .join(" and ")}{" "}
              token expired or revoked. Please reconnect below.
            </div>
          )}

          {!linkedinNeedsReconnect && linkedinExpiringSoon && (
            <div className="rounded-lg border border-yellow-200 bg-yellow-50 px-4 py-3 text-sm text-yellow-800">
              LinkedIn token expires soon. Consider reconnecting.
            </div>
          )}

          {!instagramNeedsReconnect && instagramExpiringSoon && (
            <div className="rounded-lg border border-yellow-200 bg-yellow-50 px-4 py-3 text-sm text-yellow-800">
              Instagram token expires soon. Consider updating your token.
            </div>
          )}

          <PlatformCard
            platform="linkedin"
            connected={linkedinConnected}
            username={linkedinUsername}
            connectHandler={connectLinkedIn}
            subtitle="Connect via OAuth 2.0"
            editingPlatform={editingPlatform}
            onStartEdit={startEdit}
            onRemoveAccount={removeAccount}
          />

          <PlatformCard
            platform="instagram"
            connected={instagramConnected}
            username={instagramUsername}
            connectHandler={()=>setShowInstagramForm(true)}
            subtitle="Connect via Graph API"
            editingPlatform={editingPlatform}
            onStartEdit={startEdit}
            onRemoveAccount={removeAccount}
          />


          {/* Instagram form */}

          {showInstagramForm && (

            <form
              onSubmit={handleInstagramSubmit}
              className="space-y-2"
            >

              <input
                placeholder="Instagram User ID"
                value={userId}
                onChange={(e)=>setUserId(e.target.value)}
                className="border p-2 w-full rounded"
              />

              <input
                placeholder="Instagram Access Token"
                value={accessToken}
                onChange={(e)=>setAccessToken(e.target.value)}
                className="border p-2 w-full rounded"
              />

              <button
                className="bg-pink-600 text-white px-4 py-2 rounded"
              >
                {instagramConnected ? "Update Instagram" : "Connect Instagram"}
              </button>

            </form>

          )}

        </div>

      </div>



      {/* PROFILE */}

      <div className="bg-white rounded-xl shadow p-6 space-y-4">

        <h2 className="font-semibold text-lg">
          Profile
        </h2>

        <input
          className="border p-3 w-full rounded"
          defaultValue="user@example.com"
        />

        <input
          className="border p-3 w-full rounded"
          defaultValue="Marketing Team"
        />

        <button
          className="bg-indigo-600 text-white px-6 py-2 rounded"
        >
          Save Changes
        </button>

      </div>


    </div>

  );

}